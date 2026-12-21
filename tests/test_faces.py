"""Face review and rebuilding legacy face records (no model needed: detector is faked)."""
import json
import os

import numpy as np

import faces
import scanner
from database import SessionLocal, Media, FaceLink


def _vec(seed):
    v = np.random.default_rng(seed).normal(size=512)
    return (v / np.linalg.norm(v)).tolist()


def _near(base, seed, amount=0.15):
    v = np.asarray(base) + amount * np.asarray(_vec(seed))
    return (v / np.linalg.norm(v)).tolist()


MUM, DAD, KID = _vec(1), _vec(2), _vec(3)


def _photos(tmp_path, make_jpeg, n):
    lib = tmp_path / "lib"
    for i in range(n):
        make_jpeg(f"p{i}.jpg", folder=lib, pattern=i + 1, color=(10 * i, 80, 120))
    scanner.scan_directory(str(lib), do_faces=False, process_semantic=False)
    s = SessionLocal()
    ids = sorted(m.id for m in s.query(Media))
    s.close()
    return ids


def _legacy(ids_labels):
    s = SessionLocal()
    for mid, label in ids_labels:
        s.add(FaceLink(media_id=mid, person_label=label))      # no embedding, no box: pre-1.4
    s.commit()
    s.close()


def _labels(mid):
    s = SessionLocal()
    try:
        return sorted((f.person_label, f.bbox is not None) for f in s.query(FaceLink).filter_by(media_id=mid))
    finally:
        s.close()


def _det(emb, x=0.1):
    return {"embedding": emb, "box": [x, 0.1, x + 0.3, 0.5], "prob": 0.99}


def test_rebuild_keeps_names_and_adds_positions(tmp_path, make_jpeg):
    ids = _photos(tmp_path, make_jpeg, 4)
    # p0: Mum alone · p1: Dad alone · p2: Mum + Dad · p3: Mum, but no face detectable
    _legacy([(ids[0], "Mum"), (ids[1], "Dad"), (ids[2], "Mum"), (ids[2], "Dad"), (ids[3], "Mum")])
    plan = {ids[0]: [_det(_near(MUM, 10))],
            ids[1]: [_det(_near(DAD, 11))],
            ids[2]: [_det(_near(DAD, 12), 0.6), _det(_near(MUM, 13), 0.1), _det(_near(KID, 14), 0.4)],
            ids[3]: []}
    order = iter(ids)
    stats = faces.rebuild_legacy(detect=lambda img: plan[next(order)])

    assert _labels(ids[0]) == [("Mum", True)]
    assert _labels(ids[2]) == [("Dad", True), ("Mum", True), ("Unknown", True)]
    assert _labels(ids[3]) == [("Mum", False)], "a name with no face found is kept"
    assert stats["matched"] == 4 and stats["new_unknown"] == 1 and stats["kept_without_face"] == 1
    s = SessionLocal()
    mum_face = s.query(FaceLink).filter_by(media_id=ids[2], person_label="Mum").one()
    assert json.loads(mum_face.bbox)[0] == 0.1, "Mum got Mum's face, not Dad's"
    s.close()
    assert faces.legacy_media_ids() == [], "kept names become confirmed tags, not legacy faces"


def test_review_actions_and_suggestions(tmp_path, make_jpeg):
    ids = _photos(tmp_path, make_jpeg, 3)
    s = SessionLocal()
    rows = [FaceLink(media_id=ids[0], person_label="Mum", embedding_json=json.dumps(_near(MUM, 20)),
                     bbox=json.dumps([0.1, 0.1, 0.5, 0.5])),
            FaceLink(media_id=ids[1], person_label="Unknown", embedding_json=json.dumps(_near(MUM, 21)),
                     bbox=json.dumps([0.2, 0.2, 0.6, 0.6])),
            FaceLink(media_id=ids[2], person_label="Unknown", embedding_json=json.dumps(KID),
                     bbox=json.dumps([0.2, 0.2, 0.6, 0.6]))]
    s.add_all(rows)
    s.commit()
    mum_id, unk_mum, unk_kid = (r.id for r in rows)
    s.close()

    q = faces.unknown_queue()
    assert q[0] == {"id": unk_mum, "suggestion": q[0]["suggestion"]} and q[0]["suggestion"][0] == "Mum"
    assert q[1]["suggestion"] is None

    path = faces.face_crop(unk_mum)
    assert path and os.path.exists(path)

    faces.set_label([unk_mum], "Mum")
    assert faces.faces_of("Mum")[1] == 2
    faces.set_label([unk_mum], "Unknown")            # "not Mum"
    assert unk_mum not in faces.suggest([unk_mum]), "a rejected name is never suggested again"
    faces.not_a_face([unk_kid])
    assert faces.review_counts()["unknown_faces"] == 1
    assert faces.confirm([mum_id]) == 1


def test_auto_match_respects_rejections(tmp_path, make_jpeg):
    ids = _photos(tmp_path, make_jpeg, 2)
    s = SessionLocal()
    s.add(FaceLink(media_id=ids[0], person_label="Mum", embedding_json=json.dumps(MUM), confirmed=1))
    s.add(FaceLink(media_id=ids[1], person_label="Unknown", embedding_json=json.dumps(_near(MUM, 30, 0.05))))
    s.add(FaceLink(media_id=ids[1], person_label="Unknown", embedding_json=json.dumps(_near(MUM, 31, 0.05)),
                   rejected=json.dumps(["Mum"])))
    s.commit()
    s.close()
    assert faces.auto_match_unknown() == 1


def test_video_faces_are_counted_once(monkeypatch):
    import extractors
    from PIL import Image
    monkeypatch.setattr(extractors, "grab_video_frame", lambda p, f: Image.new("RGB", (64, 64)))
    monkeypatch.setattr(extractors, "detect_faces_pil", lambda img: [_det(MUM), _det(KID)])
    assert len(extractors.detect_faces_video("x.mp4")) == 2, "same faces in 3 frames → 2, not 6"


def test_scan_finds_faces_and_upgrades_preview_scans(tmp_path, make_jpeg):
    ids = _photos(tmp_path, make_jpeg, 3)
    s = SessionLocal()
    s.query(Media).update({"faces_scanned": None})
    s.commit()
    s.close()
    cands = faces.scan_candidates()
    assert sorted(m for m, _ in cands) == ids
    plan = {ids[0]: [_det(_near(MUM, 40))], ids[1]: [_det(_near(MUM, 41))], ids[2]: []}
    res = faces.run_scan(cands, detect_one=lambda mid, fp: (plan[mid], 2))
    assert res["faces"] == 2 and res["done"] == 3 and not res["error"]
    assert _labels(ids[0])[0][0] == _labels(ids[1])[0][0] != "Unknown", "same face → same person"
    # Preview-only scans come back once the original is online; the rescan replaces them.
    assert sorted(m for m, _ in faces.scan_candidates()) == ids
    faces.run_scan([(ids[0], "x")], detect_one=lambda mid, fp: ([_det(MUM), _det(KID, 0.5)], 1))
    assert len(_labels(ids[0])) == 2
    assert ids[0] not in [m for m, _ in faces.scan_candidates()]


def test_merge_suggestions_pair_close_groups(tmp_path, make_jpeg):
    ids = _photos(tmp_path, make_jpeg, 3)
    s = SessionLocal()
    s.add(FaceLink(media_id=ids[0], person_label="Mum", embedding_json=json.dumps(MUM)))
    s.add(FaceLink(media_id=ids[1], person_label="Person_7", embedding_json=json.dumps(_near(MUM, 50, 0.05))))
    s.add(FaceLink(media_id=ids[2], person_label="Person_8", embedding_json=json.dumps(DAD)))
    s.commit()
    s.close()
    sug = faces.merge_suggestions()
    assert [(a, b) for a, b, _ in sug] == [("Mum", "Person_7")], "named person is the one kept"
    faces.mark_different("Mum", "Person_7")
    assert faces.merge_suggestions() == []

"""People page: face groups, checking faces, naming and the review queue."""
import os
import json

import streamlit as st
from sqlalchemy import func, distinct

import scanner
import undo
import faces
from app_logger import get_logger
from config import DATA_DIR
from database import (
    SessionLocal, Media, FaceLink,
)

log = get_logger(__name__)
_CACHE_DIR = os.path.join(DATA_DIR, ".cache")

from ui_common import (
    _backup, _checkpoint, _clear_filters, _empty, _go, _header, _invalidate, _media_ids_where, _placeholder, _thumb, _write_audit,
)

# ══════════════════════════════════════════════════════════════════════
# People
# ══════════════════════════════════════════════════════════════════════
@st.cache_data(ttl=60, show_spinner=False)
def _people_summary():
    s = SessionLocal()
    try:
        rows = (s.query(FaceLink.person_label, func.count(distinct(FaceLink.media_id)), func.max(FaceLink.media_id))
                .filter(FaceLink.person_label != "Unknown")
                .group_by(FaceLink.person_label)
                .order_by(func.count(distinct(FaceLink.media_id)).desc()).all())
        unknown = (s.query(func.count(distinct(FaceLink.media_id)))
                   .filter(FaceLink.person_label == "Unknown").scalar())
        return [(l, int(n), int(cover)) for l, n, cover in rows], int(unknown or 0)
    finally:
        s.close()


def _face_img(face_id, media_id):
    crop = faces.face_crop(face_id)
    if crop:
        st.image(crop, width="stretch")
    elif os.path.exists(_thumb(media_id)):
        st.image(_thumb(media_id), width="stretch")
    else:
        _placeholder()


def _face_change(label, face_ids, fn, *args):
    undo.record(label, media_ids=faces.media_ids_for_faces(face_ids))
    fn(face_ids, *args)
    _invalidate()
    st.rerun()


def _people_grid(people):
    cols_n = 6
    for row in range(0, len(people), cols_n):
        cols = st.columns(cols_n, gap="small")
        for col, (label, n, cover) in zip(cols, people[row:row + cols_n]):
            with col:
                shown, _ = faces.faces_of(label, limit=1, unconfirmed_first=False)
                if shown and shown[0]["has_box"]:
                    _face_img(shown[0]["id"], shown[0]["media_id"])
                elif os.path.exists(_thumb(cover)):
                    st.image(_thumb(cover), width="stretch")
                else:
                    _placeholder()
                st.markdown(f"<div class='card-title'>{label}</div><div class='card-meta'>{n} photos</div>",
                            unsafe_allow_html=True)
                b1, b2 = st.columns(2)
                if b1.button("Photos", key=f"ppl_{label}", type="tertiary"):
                    _clear_filters()
                    _go("Library", f_person=label)
                if b2.button("Faces", key=f"pplf_{label}", type="tertiary", help="Check this person's faces"):
                    st.session_state["ppl_check"] = label
                    st.rerun()


def _check_person(label):
    rows, total = faces.faces_of(label, limit=48)
    c1, c2 = st.columns([4, 1], vertical_alignment="center")
    c1.markdown(f"### {label}\n<span class='muted'>{total} faces · unchecked first. ✓ = this is {label}, "
                f"✗ = someone else.</span>", unsafe_allow_html=True)
    if c2.button("Back to people", icon=":material/arrow_back:", width="stretch"):
        st.session_state.pop("ppl_check", None)
        st.rerun()
    pending = [r["id"] for r in rows if not r["confirmed"]]
    if pending and st.button(f"Confirm all {len(pending)} unchecked shown", icon=":material/done_all:",
                             key="ppl_conf_all"):
        _face_change(f"Confirm faces of {label}", pending, faces.confirm)
    cols_n = 8
    for i in range(0, len(rows), cols_n):
        cols = st.columns(cols_n, gap="small")
        for col, r in zip(cols, rows[i:i + cols_n]):
            with col:
                _face_img(r["id"], r["media_id"])
                if r["confirmed"]:
                    st.caption(":material/verified: checked")
                a, b = st.columns(2)
                if not r["confirmed"] and a.button("✓", key=f"fc_ok_{r['id']}", help=f"This is {label}"):
                    _face_change(f"Confirm a face of {label}", [r["id"]], faces.confirm)
                if b.button("✗", key=f"fc_no_{r['id']}", help=f"Not {label}"):
                    _face_change(f"Not {label}", [r["id"]], faces.set_label, faces.UNKNOWN)


@st.fragment(run_every=2)
def _face_scan_progress():
    stt = faces.scan_state()
    if stt["running"]:
        st.progress(stt["done"] / max(stt["total"], 1),
                    text=f"Finding faces · {stt['done']:,}/{stt['total']:,} photos · {stt['faces']:,} faces")
    elif stt["finished"]:
        if stt["error"]:
            st.error(f"Face scan stopped: {stt['error']}")
        else:
            st.success(f"Done: {stt['faces']:,} faces found in {stt['done']:,} photos.")
        if st.button("Show results", key="face_scan_done"):
            faces._scan["finished"] = False
            _invalidate()
            st.rerun(scope="app")


@st.cache_data(ttl=30, show_spinner=False)
def _scan_todo():
    return faces.scan_candidates()


@st.cache_data(ttl=30, show_spinner=False)
def _review_counts():
    return faces.review_counts()


def _face_scan_card():
    stt = faces.scan_state()
    if stt["running"] or stt["finished"]:
        with st.container(border=True):
            _face_scan_progress()
        return
    todo = _scan_todo()
    if not todo:
        return
    online = sum(1 for _, fp in todo if os.path.exists(fp))
    with st.container(border=True):
        st.markdown("**Find faces**")
        msg = f"{len(todo):,} photos have not been checked for faces."
        if online < len(todo):
            msg += (f" {len(todo) - online:,} of them are only available as small previews, so only larger "
                    "faces will be found; they are checked again automatically once the originals are back.")
        st.caption(msg + " This runs in the background — you can keep using the app.")
        if st.button("Find faces", type="primary", icon=":material/face:", key="face_scan_go"):
            _backup("before-face-scan")
            faces.start_scan()
            _write_audit("face_scan", f"{len(todo)} photos")
            st.rerun()


def _review_faces(people):
    _face_scan_card()
    counts = _review_counts()
    names = sorted(l for l, _, _ in people if not faces.is_auto_label(l))
    if counts["legacy"]:
        with st.container(border=True):
            st.markdown("**Faces from an older version**")
            st.caption(f"Faces in {counts['legacy']:,} photos were saved by an older version without their "
                       "position, so they cannot be shown or used to recognise people in new photos. Rebuilding finds the faces again (from the "
                       "original, or the preview if the original is missing) and keeps every name you gave.")
            if st.button("Rebuild faces", type="primary", icon=":material/face_retouching_natural:",
                         key="face_rebuild"):
                ids = faces.legacy_media_ids()
                _checkpoint("before-face-rebuild", f"Rebuild faces of {len(ids)} photos", media_ids=ids)
                bar = st.progress(0.0, text="Loading the face model…")
                res = faces.rebuild_legacy(ids, progress_callback=lambda f, t: bar.progress(min(f, 1.0), text=t))
                auto = faces.auto_match_unknown()
                _write_audit("face_rebuild", json.dumps(res))
                st.session_state["flash"] = ("success",
                                             f"Faces rebuilt: {res['matched']:,} names placed on faces, "
                                             f"{res['new_unknown'] - auto:,} new faces to name, {auto:,} "
                                             f"recognised automatically. {res['kept_without_face']:,} names "
                                             "stay on their photo without a face position.")
                _invalidate()
                st.rerun()

    unnamed = [p for p in people if p[0].startswith("Person_")]
    # Groups whose faces can be shown first; ones without any preview (files missing) last.
    viewable = faces.labels_with_faces()
    unnamed.sort(key=lambda p: (p[0] not in viewable, -p[1]))
    hidden = [p for p in unnamed if p[0] not in viewable]
    unnamed = [p for p in unnamed if p[0] in viewable]
    if hidden:
        st.caption(f"{len(hidden)} more groups ({sum(p[1] for p in hidden):,} photos) can't be shown because "
                   "their files and previews are missing — reconnect the library folder to review them.")
    if unnamed:
        st.markdown("**Who are these people?**")
        st.caption("Groups of the same face. Name one and every photo of them is labelled.")
        for label, n, _ in unnamed[:12]:
            with st.container(border=True):
                rows, total = faces.faces_of(label, limit=6)
                c = st.columns([1] * 6 + [3], vertical_alignment="center")
                for col, r in zip(c[:6], rows):
                    with col:
                        _face_img(r["id"], r["media_id"])
                with c[6]:
                    name = st.text_input(f"{label} · {n} photos", key=f"nm_{label}", placeholder="Name",
                                         help="An existing name merges the two.")
                    b1, b2 = st.columns(2)
                    if b1.button("Save", key=f"nm_go_{label}", type="primary", disabled=not name.strip(),
                                 width="stretch"):
                        ids, _ = faces.faces_of(label, limit=100000)
                        _face_change(f"Name {label} {name.strip()}", [r["id"] for r in ids],
                                     faces.set_label, name.strip())
                    if b2.button("Not one person", key=f"nm_split_{label}", width="stretch",
                                 help="Return these faces to Unrecognised to name them one by one"):
                        ids, _ = faces.faces_of(label, limit=100000)
                        _face_change(f"Split {label}", [r["id"] for r in ids], faces.set_label, faces.UNKNOWN)

    sugg = faces.merge_suggestions()
    if sugg:
        st.markdown("**Same person?**")
        st.caption("These groups look alike. Joining them helps recognise this person in new photos.")
        for keep, merge, dist in sugg:
            with st.container(border=True):
                c = st.columns([1, 1, 1, 0.3, 1, 1, 1, 2.2], vertical_alignment="center")
                for k, label in ((0, keep), (4, merge)):
                    rows, _ = faces.faces_of(label, limit=3, unconfirmed_first=False)
                    for col, r in zip(c[k:k + 3], rows):
                        with col:
                            _face_img(r["id"], r["media_id"])
                c[3].markdown("<div style='text-align:center'>?</div>", unsafe_allow_html=True)
                with c[7]:
                    st.caption(f"{keep} · {merge}")
                    if st.button("Same person", key=f"ms_yes_{merge}", type="primary", width="stretch"):
                        _checkpoint("before-people-rename", f"Join {merge} into {keep}",
                                    media_ids=_media_ids_where(Media.faces.any(FaceLink.person_label == merge)))
                        scanner.merge_person_labels(merge, keep)
                        _invalidate()
                        st.rerun()
                    if st.button("Different people", key=f"ms_no_{merge}", width="stretch"):
                        faces.mark_different(keep, merge)
                        st.rerun()

    queue = faces.unknown_queue(limit=24)
    st.markdown(f"**Unrecognised faces** <span class='muted'>· {counts['unknown_faces']:,}</span>",
                unsafe_allow_html=True)
    if not queue:
        st.caption("Nothing to review." if not counts["legacy"] else "Rebuild faces first to review them here.")
        return
    cols_n = 6
    for i in range(0, len(queue), cols_n):
        cols = st.columns(cols_n, gap="small")
        for col, q in zip(cols, queue[i:i + cols_n]):
            fid = q["id"]
            with col:
                _face_img(fid, faces.media_ids_for_faces([fid])[0])
                if q["suggestion"]:
                    who = q["suggestion"][0]
                    if st.button(f"{who}?", key=f"uq_yes_{fid}", type="primary", width="stretch",
                                 help="Looks like this person — click to confirm"):
                        _face_change(f"Name a face {who}", [fid], faces.set_label, who)
                with st.popover("Who is it?", width="stretch"):
                    pick = st.selectbox("Person", ["New name…"] + names, key=f"uq_pick_{fid}")
                    typed = st.text_input("Name", key=f"uq_new_{fid}") if pick == "New name…" else pick
                    if st.button("Save", key=f"uq_go_{fid}", type="primary", disabled=not (typed or "").strip()):
                        _face_change(f"Name a face {typed.strip()}", [fid], faces.set_label, typed.strip())
                    if st.button("Not a face", key=f"uq_nf_{fid}", icon=":material/block:"):
                        _face_change("Remove a false face", [fid], faces.not_a_face)


def page_people():
    _header("People", "Faces are recognised on this computer. Name someone once and new photos of them "
                      "are labelled automatically.")
    people, unknown = _people_summary()
    counts = _review_counts()
    if not people and not counts["unknown_faces"]:
        _empty("No people yet", "Find faces in your photos below, or import with face recognition on.")
        _face_scan_card()
        return
    if st.session_state.get("ppl_check") in {p[0] for p in people}:
        _check_person(st.session_state["ppl_check"])
        return

    todo = counts["unnamed_people"] + counts["unknown_faces"] + (1 if counts["legacy"] else 0)
    # Fixed option labels: a label that changes (e.g. with a count) makes Streamlit
    # treat it as a new widget and jump back to "People" after every action.
    v1, v2 = st.columns([2, 5], vertical_alignment="center")
    with v1:
        view = st.segmented_control("View", ["People", "Review"], default="People", key="ppl_view",
                                    label_visibility="collapsed")
    if todo:
        v2.caption(f":material/pending_actions: {todo:,} to review")
    if view == "Review":
        _review_faces(people)
        return

    with st.expander("Rename or merge people", icon=":material/edit:"):
        labels = [p[0] for p in people]
        c1, c2, c3 = st.columns([2, 2, 1], vertical_alignment="bottom")
        old = c1.selectbox("Person", labels, key="ppl_old")
        new = c2.text_input("New name", key="ppl_new", placeholder="e.g. Mom")
        if c3.button("Save", type="primary", width="stretch", disabled=not new.strip(), key="ppl_save"):
            _checkpoint("before-people-rename", f"Rename {old} → {new.strip()}",
                        media_ids=_media_ids_where(Media.faces.any(FaceLink.person_label == old)))
            n = scanner.merge_person_labels(old, new.strip())
            _write_audit("rename", f"{old!r} → {new.strip()!r} ({n} faces)")
            _invalidate()
            st.rerun()
        if new.strip() in labels and new.strip() != old:
            st.caption(f"“{new.strip()}” already exists — saving merges both into one person.")

    unnamed = sum(1 for p in people if p[0].startswith("Person_"))
    st.markdown(f"<div class='muted' style='margin:.4rem 0 1rem'>{len(people)} people"
                f"{f' · {unnamed} unnamed' if unnamed else ''}"
                f"{f' · {unknown} photos with unrecognised faces' if unknown else ''}</div>",
                unsafe_allow_html=True)
    shown = faces.labels_with_faces()
    # People whose faces can be shown first; the rest (files and previews missing) after them.
    _people_grid(sorted(people, key=lambda p: (p[0] not in shown and not os.path.exists(_thumb(p[2])), -p[1])))



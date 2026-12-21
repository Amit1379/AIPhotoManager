import json

import numpy as np
import pytest
import torch

from database import SessionLocal, Media, SemanticEmbedding
from semantic import SemanticEngine, EmbeddingIndex


class _Cfg:
    projection_dim = 4


class _FakeModel:
    config = _Cfg()

    def __init__(self):
        self.visual_projection = torch.nn.Linear(6, 4, bias=False)
        self.text_projection = torch.nn.Linear(6, 4, bias=False)


class _Out:
    def __init__(self, t):
        self.pooler_output = t


@pytest.mark.parametrize("raw", [
    torch.tensor([[3.0, 4.0, 0.0, 0.0]]),             # transformers < 5: tensor
    _Out(torch.tensor([[3.0, 4.0, 0.0, 0.0]])),       # transformers 5: projected pooler_output
])
def test_as_embedding_handles_both_apis(raw):
    eng = SemanticEngine()
    eng.model = _FakeModel()
    out = eng._as_embedding(raw, "image")
    assert out.shape == (1, 4)
    assert torch.allclose(out, torch.tensor([[0.6, 0.8, 0.0, 0.0]]))


def test_as_embedding_projects_unprojected_output():
    eng = SemanticEngine()
    eng.model = _FakeModel()
    out = eng._as_embedding(_Out(torch.ones(1, 6)), "text")
    assert out.shape == (1, 4)
    assert torch.allclose(out.norm(dim=-1), torch.ones(1))


def test_embedding_index_search_and_refresh():
    s = SessionLocal()
    ids = []
    for i, vec in enumerate([[1, 0, 0], [0, 1, 0], [0.8, 0.6, 0]]):
        m = Media(filepath=f"/x/{i}.jpg", filename=f"{i}.jpg", media_type="photo")
        s.add(m)
        s.flush()
        ids.append(m.id)
        s.add(SemanticEmbedding(media_id=m.id, embedding_json=json.dumps(vec)))
    s.commit()

    idx = EmbeddingIndex()
    hits = idx.search(s, np.array([1, 0, 0], dtype=np.float32), threshold=0.5)
    assert [h[0] for h in hits] == [ids[0], ids[2]]
    hits = idx.search(s, np.array([1, 0, 0], dtype=np.float32), threshold=0.5, allowed_ids=[ids[2]])
    assert [h[0] for h in hits] == [ids[2]]

    # New rows are picked up without manual invalidation.
    m = Media(filepath="/x/new.jpg", filename="new.jpg", media_type="photo")
    s.add(m)
    s.flush()
    s.add(SemanticEmbedding(media_id=m.id, embedding_json=json.dumps([0.99, 0.1, 0])))
    s.commit()
    hits = idx.search(s, np.array([1, 0, 0], dtype=np.float32), threshold=0.5)
    assert m.id in [h[0] for h in hits]
    s.close()


def _clip_cached():
    try:
        from huggingface_hub import try_to_load_from_cache
        from config import CLIP_MODEL_ID
        return isinstance(try_to_load_from_cache(CLIP_MODEL_ID, "config.json"), str)
    except Exception:
        return False


@pytest.mark.skipif(not _clip_cached(), reason="CLIP weights not cached locally")
def test_real_clip_ranks_matching_text_first(make_jpeg):
    eng = SemanticEngine()
    red = make_jpeg("red.jpg", color=(230, 20, 20), size=(224, 224))
    blue = make_jpeg("blue.jpg", color=(20, 20, 230), size=(224, 224))
    embs = eng.extract_batch_embeddings([red, blue])
    assert all(embs.values()), "embeddings must be produced (regression: transformers 5)"
    q = eng.get_text_embedding("a plain red square")
    r = float(np.dot(q, json.loads(embs[red])))
    b = float(np.dot(q, json.loads(embs[blue])))
    assert r > b


def test_backfill_survives_a_photo_removed_mid_run(make_jpeg):
    import backfill
    s = SessionLocal()
    paths = [str(make_jpeg(f"b{i}.jpg", pattern=i + 1)) for i in range(3)]
    for p in paths:
        s.add(Media(filepath=p, filename=p.rsplit("\\", 1)[-1], media_type="photo"))
    s.commit()
    ids = [m.id for m in s.query(Media).order_by(Media.id)]
    s.close()

    class Engine:
        def extract_batch_embeddings(self, srcs, batch_size=32):
            d = SessionLocal()
            d.query(Media).filter(Media.id == ids[0]).delete()     # e.g. an undo removes it meanwhile
            d.commit()
            d.close()
            return {src: json.dumps([0.1] * 512) for src in srcs}

    backfill._run_once(Engine())
    assert backfill.get_state().get("error") is None
    s = SessionLocal()
    got = {r[0] for r in s.query(SemanticEmbedding.media_id)}
    s.close()
    assert got == set(ids[1:])

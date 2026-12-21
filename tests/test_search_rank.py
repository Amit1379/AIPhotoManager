"""Search relevance adapts to each library instead of one fixed cut-off."""
import json

import numpy as np

import semantic
from database import SessionLocal, Media, SemanticEmbedding


def _unit(v):
    v = np.asarray(v, dtype=np.float32)
    return v / np.linalg.norm(v)


def _library(n, matches, dim=32, seed=0):
    """Like CLIP: a query and the generic text score about the same on unrelated
    photos; real matches score clearly higher for the query."""
    rng = np.random.default_rng(seed)
    e = np.eye(dim)
    centre = _unit(np.ones(dim))
    generic = _unit(centre + 0.5 * e[1])
    query = _unit(centre + 0.5 * e[2])
    s = SessionLocal()
    for i in range(n):
        v = centre + 0.05 * rng.normal(size=dim)
        if i < matches:
            v = v + 0.25 * e[2]
        m = Media(filepath=f"C:/x/{i}.jpg", filename=f"{i}.jpg", media_type="photo")
        s.add(m)
        s.flush()
        s.add(SemanticEmbedding(media_id=m.id, embedding_json=json.dumps(_unit(v).tolist())))
    s.commit()
    s.close()
    return query, generic


def test_strong_matches_rise_above_library_noise():
    q, g = _library(300, matches=5)
    s = SessionLocal()
    best, more = semantic.EmbeddingIndex().ranked(s, q, g)
    s.close()
    s = SessionLocal()
    real = {m.id for m in s.query(Media).filter(Media.filename.in_([f"{i}.jpg" for i in range(5)]))}
    s.close()
    assert real <= {b[0] for b in best}, "every real match is among the best"
    assert len(best) <= 8, "and hardly any noise (a fixed cut-off would return dozens)"
    assert all(a[1] >= b[1] for a, b in zip(best, best[1:]))


def test_small_library_uses_margin_only():
    q, g = _library(10, matches=2)
    s = SessionLocal()
    best, _ = semantic.EmbeddingIndex().ranked(s, q, g)
    s.close()
    assert len(best) == 2


def test_allowed_ids_filter():
    q, g = _library(100, matches=4)
    s = SessionLocal()
    first = s.query(Media.id).order_by(Media.id).first()[0]
    best, more = semantic.EmbeddingIndex().ranked(s, q, g, allowed_ids=[first])
    s.close()
    assert [b[0] for b in best] == [first]

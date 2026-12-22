"""
semantic.py — CLIP embeddings for natural-language photo search.

Model weights are loaded from the local Hugging Face cache first; the network
is only contacted if the model has never been downloaded (first run).
"""

import json
import os
import threading

import numpy as np
import torch
from PIL import ImageOps
from transformers import CLIPProcessor, CLIPModel

from app_logger import get_logger
from config import BUNDLED_CLIP_DIR, CLIP_MODEL_ID

log = get_logger(__name__)


def _open_rgb(path):
    """Open an image (incl. HEIC/RAW when supported) upright and in RGB."""
    from extractors import open_image
    img = open_image(path)
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:
        pass
    return img.convert("RGB")


class SemanticEngine:
    def __init__(self):
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.model_id = BUNDLED_CLIP_DIR if os.path.isfile(os.path.join(BUNDLED_CLIP_DIR, "config.json")) \
            else CLIP_MODEL_ID
        self.model = None
        self.processor = None
        self._load_lock = threading.Lock()
        # Inference is not guaranteed thread-safe; serialise forward passes.
        self._infer_lock = threading.Lock()

    # ── Model loading ────────────────────────────────────────────────
    def load_model(self):
        if self.model is not None:
            return
        with self._load_lock:
            if self.model is not None:
                return
            log.info("Loading CLIP model (%s) on %s …", self.model_id, self.device)
            try:
                model = CLIPModel.from_pretrained(self.model_id, local_files_only=True)
                processor = CLIPProcessor.from_pretrained(self.model_id, local_files_only=True)
            except Exception:
                log.info("CLIP model not cached locally — downloading once.")
                model = CLIPModel.from_pretrained(self.model_id)
                processor = CLIPProcessor.from_pretrained(self.model_id)
            self.processor = processor
            self.model = model.to(self.device).eval()
            log.info("CLIP model ready.")

    # ── Output normalisation ─────────────────────────────────────────
    def _as_embedding(self, feats, kind: str) -> torch.Tensor:
        """
        Return L2-normalised projected embeddings as a tensor.

        transformers < 5 returns a tensor from get_*_features; transformers 5
        returns a ModelOutput whose pooler_output is already projected. Handle
        both, and apply the projection only when the width says it is needed.
        """
        if not isinstance(feats, torch.Tensor):
            for attr in (f"{kind}_embeds", "pooler_output"):
                val = getattr(feats, attr, None)
                if isinstance(val, torch.Tensor):
                    feats = val
                    break
            else:
                raise TypeError(f"Unexpected CLIP output type: {type(feats)!r}")
        proj_dim = getattr(self.model.config, "projection_dim", feats.shape[-1])
        if feats.shape[-1] != proj_dim:
            proj = self.model.visual_projection if kind == "image" else self.model.text_projection
            feats = proj(feats)
        return feats / feats.norm(dim=-1, keepdim=True).clamp_min(1e-12)

    # ── Image embeddings ─────────────────────────────────────────────
    def _embed_images(self, images) -> np.ndarray:
        inputs = self.processor(images=images, return_tensors="pt").to(self.device)
        with self._infer_lock, torch.no_grad():
            feats = self.model.get_image_features(**inputs)
            feats = self._as_embedding(feats, "image")
        return feats.cpu().numpy().astype(np.float32)

    def embed_pil(self, image) -> str | None:
        """Embedding (JSON) for an in-memory PIL image, e.g. a video frame."""
        self.load_model()
        try:
            return json.dumps(self._embed_images([image.convert("RGB")])[0].tolist())
        except Exception as exc:
            log.warning("Embedding failed for in-memory image: %s", exc)
            return None

    def extract_image_embedding(self, image_path):
        self.load_model()
        try:
            return json.dumps(self._embed_images([_open_rgb(image_path)])[0].tolist())
        except Exception as exc:
            log.warning("Embedding failed for %s: %s", image_path, exc)
            return None

    def extract_batch_embeddings(self, image_paths, batch_size=16):
        """Process images in batched CLIP forward passes.
        Returns dict: image_path → json embedding (or None on failure).
        Images are decoded lazily per batch to bound memory use.
        """
        self.load_model()
        results = {}
        paths = list(image_paths)
        for i in range(0, len(paths), batch_size):
            chunk = paths[i:i + batch_size]
            batch = []
            for p in chunk:
                try:
                    batch.append((p, _open_rgb(p)))
                except Exception as exc:
                    log.debug("Cannot open %s for embedding: %s", p, exc)
                    results[p] = None
            if not batch:
                continue
            try:
                embs = self._embed_images([img for _, img in batch])
                for j, (path, _) in enumerate(batch):
                    results[path] = json.dumps(embs[j].tolist())
            except Exception as exc:
                log.warning("Batch CLIP failed at offset %d: %s — falling back to single-image", i, exc)
                for path, _ in batch:
                    results[path] = self.extract_image_embedding(path)
        return results

    # ── Text embeddings ──────────────────────────────────────────────
    def get_text_embedding(self, text_query):
        self.load_model()
        inputs = self.processor(text=[text_query], return_tensors="pt",
                                padding=True, truncation=True).to(self.device)
        with self._infer_lock, torch.no_grad():
            feats = self.model.get_text_features(**inputs)
            feats = self._as_embedding(feats, "text")
        return feats.cpu().numpy()[0].astype(np.float32)

    @staticmethod
    def calculate_similarity(query_emb, stored_emb_json):
        try:
            stored = np.array(json.loads(stored_emb_json))
            return float(np.dot(query_emb, stored))
        except Exception:
            return 0.0


# ── Vector index (cached embedding matrix) ────────────────────────────

class EmbeddingIndex:
    """
    In-memory matrix of all stored CLIP embeddings.

    Rebuilt only when the embeddings table changes (row count / max id), so a
    search is one matrix-vector product instead of parsing thousands of JSON
    strings per query.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._sig = None
        self._ids = np.zeros(0, dtype=np.int64)
        self._mat = np.zeros((0, 0), dtype=np.float32)

    def _signature(self, session):
        from sqlalchemy import func
        from database import SemanticEmbedding
        return session.query(func.count(SemanticEmbedding.id), func.max(SemanticEmbedding.id)).one()

    def _refresh(self, session):
        from database import SemanticEmbedding
        sig = tuple(self._signature(session))
        if sig == self._sig:
            return
        ids, vecs = [], []
        for mid, emb in session.query(SemanticEmbedding.media_id, SemanticEmbedding.embedding_json):
            try:
                vecs.append(np.asarray(json.loads(emb), dtype=np.float32))
                ids.append(mid)
            except Exception:
                continue
        if vecs:
            dim = max(set(len(v) for v in vecs), key=[len(v) for v in vecs].count)
            keep = [k for k, v in enumerate(vecs) if len(v) == dim]
            self._mat = np.vstack([vecs[k] for k in keep])
            self._ids = np.asarray([ids[k] for k in keep], dtype=np.int64)
        else:
            self._mat = np.zeros((0, 0), dtype=np.float32)
            self._ids = np.zeros(0, dtype=np.int64)
        self._sig = sig
        log.info("Embedding index rebuilt: %d vectors.", len(self._ids))

    def ranked(self, session, query_vec, generic_vec=None, allowed_ids=None):
        """
        Relevance that adapts to each library. CLIP scores drift from query to
        query, so a fixed cut-off returns hundreds of weak hits for some words
        and nothing for others. Instead each photo's score is compared with
        its score for a generic "a photo" (what the query adds) and with the
        rest of the library (how unusual the match is).
        Returns (best, more): [(media_id, score)] for strong matches and for
        weaker ones that can be shown on request.
        """
        with self._lock:
            self._refresh(session)
            if not len(self._ids) or self._mat.shape[1] != len(query_vec):
                return [], []
            scores = self._mat @ np.asarray(query_vec, dtype=np.float32)
            base = self._mat @ np.asarray(generic_vec, dtype=np.float32) if generic_vec is not None else 0.0
            ids = self._ids
        margin = scores - base
        if len(ids) >= 50:
            # Median/MAD rather than mean/std: many real matches must not
            # inflate the spread and hide each other.
            med = float(np.median(margin))
            mad = float(np.median(np.abs(margin - med))) * 1.4826
            z = (margin - med) / max(mad, 1e-6)
            strong = (z >= 3.0) & (margin >= 0.02)
            weak = (z >= 2.0) & (margin >= 0.0) & ~strong
        else:
            # Too few photos to judge what is unusual: rely on the margin alone.
            strong = margin >= 0.04
            weak = (margin >= 0.015) & ~strong
        if allowed_ids is not None:
            ok = np.isin(ids, np.fromiter(allowed_ids, dtype=np.int64))
            strong &= ok
            weak &= ok
        out = []
        for mask in (strong, weak):
            idx = np.nonzero(mask)[0]
            out.append([(int(ids[k]), float(margin[k])) for k in idx[np.argsort(-margin[idx])]])
        return out[0], out[1]

    def search(self, session, query_vec, threshold=0.0, allowed_ids=None):
        """Return [(media_id, score)] sorted by score desc, score > threshold."""
        with self._lock:
            self._refresh(session)
            if not len(self._ids) or self._mat.shape[1] != len(query_vec):
                return []
            scores = self._mat @ np.asarray(query_vec, dtype=np.float32)
            ids = self._ids
        mask = scores > threshold
        if allowed_ids is not None:
            mask &= np.isin(ids, np.fromiter(allowed_ids, dtype=np.int64))
        idx = np.nonzero(mask)[0]
        order = idx[np.argsort(-scores[idx])]
        return [(int(ids[k]), float(scores[k])) for k in order]

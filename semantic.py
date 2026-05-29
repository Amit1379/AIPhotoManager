import json
import numpy as np
import torch
from PIL import Image
from transformers import CLIPProcessor, CLIPModel

from app_logger import get_logger
from config import CLIP_MODEL_ID

log = get_logger(__name__)


class SemanticEngine:
    def __init__(self):
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.model_id = CLIP_MODEL_ID
        self.model = None
        self.processor = None

    def load_model(self):
        if self.model is not None:
            return
        log.info("Loading CLIP model (%s) on %s …", self.model_id, self.device)
        self.model = CLIPModel.from_pretrained(self.model_id).to(self.device)
        self.processor = CLIPProcessor.from_pretrained(self.model_id)
        log.info("CLIP model ready.")

    def extract_image_embedding(self, image_path):
        self.load_model()
        try:
            image = Image.open(image_path).convert("RGB")
            inputs = self.processor(images=image, return_tensors="pt").to(self.device)
            with torch.no_grad():
                feats = self.model.get_image_features(**inputs)
            if not isinstance(feats, torch.Tensor):
                feats = self.model.visual_projection(feats.pooler_output)
            feats = feats / feats.norm(dim=-1, keepdim=True)
            return json.dumps(feats.cpu().numpy()[0].tolist())
        except Exception as exc:
            log.warning("Embedding failed for %s: %s", image_path, exc)
            return None

    def extract_batch_embeddings(self, image_paths, batch_size=16):
        """Process images in batched CLIP forward passes.
        Returns dict: image_path → json embedding (or None on failure).
        """
        self.load_model()
        results = {}
        valid = []
        for p in image_paths:
            try:
                valid.append((p, Image.open(p).convert("RGB")))
            except Exception as exc:
                log.debug("Cannot open %s for embedding: %s", p, exc)
                results[p] = None

        for i in range(0, len(valid), batch_size):
            batch = valid[i:i + batch_size]
            paths_batch = [b[0] for b in batch]
            imgs_batch = [b[1] for b in batch]
            try:
                inputs = self.processor(images=imgs_batch, return_tensors="pt", padding=True).to(self.device)
                with torch.no_grad():
                    feats = self.model.get_image_features(**inputs)
                feats = feats / feats.norm(dim=-1, keepdim=True)
                embs = feats.cpu().numpy()
                for j, path in enumerate(paths_batch):
                    results[path] = json.dumps(embs[j].tolist())
            except Exception as exc:
                log.warning("Batch CLIP failed at offset %d: %s — falling back to single-image", i, exc)
                for path, _ in batch:
                    results[path] = self.extract_image_embedding(path)
        return results

    def get_text_embedding(self, text_query):
        self.load_model()
        inputs = self.processor(text=[text_query], return_tensors="pt", padding=True).to(self.device)
        with torch.no_grad():
            feats = self.model.get_text_features(**inputs)
        if not isinstance(feats, torch.Tensor):
            feats = self.model.text_projection(feats.pooler_output)
        feats = feats / feats.norm(dim=-1, keepdim=True)
        return feats.cpu().numpy()[0]

    @staticmethod
    def calculate_similarity(query_emb, stored_emb_json):
        try:
            stored = np.array(json.loads(stored_emb_json))
            return float(np.dot(query_emb, stored))
        except Exception:
            return 0.0

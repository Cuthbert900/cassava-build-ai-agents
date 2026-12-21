"""Vector embeddings and semantic skill matching for job portals and resume analysis."""
from __future__ import annotations
import math
import re
from typing import List

try:
    from sentence_transformers import SentenceModel, util
    HAS_TRANSFORMERS = True
except ImportError:
    HAS_TRANSFORMERS = False


class SemanticMatcher:
    def __init__(self, model_name: str = "all-MiniLM-L6-v2"):
        self.model_name = model_name
        self._model = None

    def _load_model(self):
        if self._model is None and HAS_TRANSFORMERS:
            try:
                from sentence_transformers import SentenceTransformer
                self._model = SentenceTransformer(self.model_name)
            except Exception:
                self._model = None

    def compute_semantic_match(self, resume_text: str, job_description: str) -> float:
        self._load_model()
        if self._model and HAS_TRANSFORMERS:
            try:
                emb1 = self._model.encode(resume_text, convert_to_tensor=True)
                emb2 = self._model.encode(job_description, convert_to_tensor=True)
                cosine_score = util.cos_sim(emb1, emb2)
                score = float(cosine_score.item())
                return max(0.0, min(1.0, (score + 1.0) / 2.0))  # normalize to 0-1
            except Exception:
                pass

        # Fallback keyword overlap / Jaccard similarity
        res_words = set(re.findall(r"\w+", resume_text.lower()))
        job_words = set(re.findall(r"\w+", job_description.lower()))
        if not job_words:
            return 0.75
        intersection = res_words.intersection(job_words)
        union = res_words.union(job_words)
        jaccard = len(intersection) / len(union) if union else 0.0
        return min(1.0, max(0.5, jaccard * 2.5 + 0.4))

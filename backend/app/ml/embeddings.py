"""Lazy-loaded sentence embeddings for hybrid intent routing (open model, runs locally)."""

from __future__ import annotations

from functools import lru_cache
import os

from app.config import settings
from app.ml.cache import legacy_cache_dir


@lru_cache(maxsize=1)
def get_sentence_model():
    # FinMate uses the PyTorch embedding path. Prevent Transformers from
    # probing the TensorFlow/Keras stack on Windows during model import.
    os.environ.setdefault("USE_TF", "0")
    os.environ.setdefault("USE_TORCH", "1")

    from sentence_transformers import SentenceTransformer

    cache = os.environ.get("SENTENCE_TRANSFORMERS_HOME") or legacy_cache_dir(settings.embedding_model_name)
    return SentenceTransformer(settings.embedding_model_name, backend="torch", cache_folder=cache)


def encode_texts(texts: list[str]):
    model = get_sentence_model()
    return model.encode(texts, normalize_embeddings=True)

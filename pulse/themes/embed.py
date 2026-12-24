"""Local text embeddings for the theme engine: TF-IDF (default) or sentence-transformers."""

from __future__ import annotations

import importlib.util
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
from scipy import sparse
from sklearn.feature_extraction.text import TfidfVectorizer

from pulse.logging_setup import get_logger

log = get_logger("pulse.themes.embed")

Backend = Literal["auto", "tfidf", "sentence"]
Matrix = np.ndarray | sparse.csr_matrix

_PLACEHOLDER = re.compile(r"\[[a-z_]+\]")


def prep_text(text: str) -> str:
    """Lowercase and drop PII placeholders like [txn_id] so they don't become features."""
    return _PLACEHOLDER.sub(" ", text.lower())


@dataclass
class Embeddings:
    reviews: Matrix
    """One L2-normalized row per review."""
    seeds: np.ndarray
    """One L2-normalized dense row per seed prototype."""
    backend: str


def normalize_rows(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return m / norms


def sentence_available() -> bool:
    return importlib.util.find_spec("sentence_transformers") is not None


def embed_tfidf(texts: list[str], seed_texts: list[str]) -> Embeddings:
    vec = TfidfVectorizer(
        preprocessor=prep_text,
        ngram_range=(1, 2),
        sublinear_tf=True,
        stop_words="english",
        token_pattern=r"(?u)\b[a-z0-9][a-z0-9&]+\b",
    )
    vec.fit(texts + seed_texts)
    reviews = vec.transform(texts).tocsr()
    seeds = vec.transform(seed_texts).toarray() if seed_texts else np.zeros((0, reviews.shape[1]))
    return Embeddings(reviews=reviews, seeds=normalize_rows(seeds), backend="tfidf")


def embed_sentence(
    texts: list[str],
    ids: list[str],
    seed_texts: list[str],
    model_name: str,
    cache_dir: Path | None = None,
) -> Embeddings:
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer(model_name)
    cache = _load_cache(cache_dir, model_name)
    missing = [i for i, rid in enumerate(ids) if rid not in cache]
    if missing:
        vecs = model.encode(
            [prep_text(texts[i]) for i in missing],
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        for i, v in zip(missing, vecs, strict=True):
            cache[ids[i]] = np.asarray(v, dtype=np.float32)
        _save_cache(cache_dir, model_name, cache)
    log.info("sentence embeddings", extra={"cached": len(ids) - len(missing),
                                           "computed": len(missing)})

    reviews = np.vstack([cache[rid] for rid in ids]) if ids else np.zeros((0, 1), np.float32)
    seeds = (
        model.encode([prep_text(t) for t in seed_texts], normalize_embeddings=True)
        if seed_texts
        else np.zeros((0, reviews.shape[1]), np.float32)
    )
    return Embeddings(
        reviews=normalize_rows(reviews),
        seeds=normalize_rows(np.asarray(seeds)),
        backend=f"sentence:{model_name}",
    )


def embed(
    texts: list[str],
    ids: list[str],
    seed_texts: list[str],
    backend: Backend = "auto",
    model_name: str = "sentence-transformers/all-MiniLM-L6-v2",
    cache_dir: Path | None = None,
) -> Embeddings:
    if backend == "sentence" and not sentence_available():
        raise RuntimeError(
            "themes.backend is 'sentence' but sentence-transformers is not installed; "
            "run `pip install -e .[ml]` or set themes.backend to 'tfidf'"
        )
    if backend == "sentence" or (backend == "auto" and sentence_available()):
        try:
            return embed_sentence(texts, ids, seed_texts, model_name, cache_dir)
        except Exception as e:
            if backend == "sentence":
                raise
            log.warning("sentence embeddings unavailable, using TF-IDF",
                        extra={"error": f"{type(e).__name__}: {e}"})
    return embed_tfidf(texts, seed_texts)


def _cache_file(cache_dir: Path, model_name: str) -> Path:
    return cache_dir / (re.sub(r"[^A-Za-z0-9._-]+", "_", model_name) + ".npz")


def _load_cache(cache_dir: Path | None, model_name: str) -> dict[str, np.ndarray]:
    if cache_dir is None:
        return {}
    path = _cache_file(cache_dir, model_name)
    if not path.is_file():
        return {}
    data = np.load(path, allow_pickle=False)
    return dict(zip(data["ids"].tolist(), data["vectors"], strict=True))


def _save_cache(cache_dir: Path | None, model_name: str, cache: dict[str, np.ndarray]) -> None:
    if cache_dir is None or not cache:
        return
    cache_dir.mkdir(parents=True, exist_ok=True)
    ids = list(cache)
    np.savez(_cache_file(cache_dir, model_name), ids=np.array(ids),
             vectors=np.vstack([cache[i] for i in ids]))

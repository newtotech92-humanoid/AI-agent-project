"""Seed-guided assignment of reviews to at most `max_themes` themes (no LLM)."""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
from sklearn.cluster import KMeans

from pulse.themes.embed import Matrix, normalize_rows, prep_text

RANDOM_STATE = 42


@dataclass
class Assignment:
    labels: np.ndarray
    """Theme index per review, in [0, k)."""
    scores: np.ndarray
    """(n, k) combined similarity + keyword score."""
    centroids: np.ndarray
    """(k, d) L2-normalized dense centroids."""
    no_signal: np.ndarray
    """Boolean mask of reviews with no theme signal, placed by the fallback rule."""
    iterations: int


def _keyword_pattern(keywords: list[str]) -> re.Pattern[str] | None:
    terms = sorted({k.strip().lower() for k in keywords if k.strip()}, key=len, reverse=True)
    if not terms:
        return None
    alt = "|".join(re.escape(t) for t in terms)
    return re.compile(rf"(?<![a-z0-9])(?:{alt})(?![a-z0-9])")


def keyword_scores(texts: list[str], keyword_sets: list[list[str]]) -> np.ndarray:
    """(n, k) matrix in [0, 1]: saturating count of seed keyword hits per review."""
    out = np.zeros((len(texts), len(keyword_sets)))
    patterns = [_keyword_pattern(ks) for ks in keyword_sets]
    for i, text in enumerate(texts):
        t = prep_text(text)
        for j, pat in enumerate(patterns):
            if pat is not None:
                out[i, j] = len(pat.findall(t))
    return 1.0 - np.exp(-out)


def _row_mean(x: Matrix, mask: np.ndarray) -> np.ndarray:
    return np.asarray(x[np.flatnonzero(mask)].mean(axis=0)).ravel()


def seed_guided_assign(
    x: Matrix,
    seeds: np.ndarray,
    kw: np.ndarray,
    ratings: np.ndarray,
    *,
    keyword_weight: float,
    seed_anchor: float,
    refine_iters: int,
    min_similarity: float,
    other_index: int | None = None,
) -> Assignment:
    """Assign each review to its best seed, then refine centroids k-means style.

    Centroids are a blend of the seed prototype and the mean of assigned reviews, so a large
    generic cluster (e.g. 5-star praise) cannot drift away from its seed and swallow others.
    Reviews below `min_similarity` go to `other_index` if given. Otherwise they keep their
    nearest centroid, and reviews with zero similarity to every theme go to the theme whose
    average rating is closest to theirs.
    """
    n, k = x.shape[0], seeds.shape[0]
    centroids = seeds.copy()
    labels = np.full(n, -1)
    iterations = 0
    for it in range(refine_iters + 1):
        scores = np.asarray(x @ centroids.T) + keyword_weight * kw
        new_labels = scores.argmax(axis=1)
        signal = scores.max(axis=1) >= min_similarity
        iterations = it
        if np.array_equal(new_labels, labels) or it == refine_iters:
            labels = new_labels
            break
        labels = new_labels
        blended = seeds.copy()
        for j in range(k):
            members = (labels == j) & signal
            if members.any():
                blended[j] = seed_anchor * seeds[j] + (1 - seed_anchor) * _row_mean(x, members)
        centroids = normalize_rows(blended)

    no_signal = scores.max(axis=1) < min_similarity
    if no_signal.any() and other_index is not None:
        labels = labels.copy()
        labels[no_signal] = other_index
    else:
        # Weak-signal reviews keep their nearest centroid; only reviews sharing no vocabulary
        # at all with any theme fall back to rating, so generic rants don't pad one theme.
        zero = scores.max(axis=1) <= 0
        if zero.any():
            labels = labels.copy()
            labels[zero] = _nearest_by_rating(labels, ratings, zero, k)
    return Assignment(labels, scores, centroids, no_signal, iterations)


def _nearest_by_rating(
    labels: np.ndarray, ratings: np.ndarray, no_signal: np.ndarray, k: int
) -> np.ndarray:
    signal = ~no_signal
    sizes = np.array([np.sum(signal & (labels == j)) for j in range(k)])
    if sizes.sum() == 0:
        return np.zeros(int(no_signal.sum()), dtype=int)
    avgs = np.array([
        ratings[signal & (labels == j)].mean() if sizes[j] else np.inf for j in range(k)
    ])
    dist = np.abs(ratings[no_signal][:, None] - avgs[None, :])
    # Ties go to the larger theme: subtract a tiny size-proportional bonus.
    dist = dist - 1e-6 * sizes[None, :] / max(sizes.max(), 1)
    return dist.argmin(axis=1)


def unsupervised_assign(x: Matrix, k: int) -> Assignment:
    """Plain KMeans when no seeds are configured."""
    n = x.shape[0]
    k = max(1, min(k, n))
    km = KMeans(n_clusters=k, n_init=10, random_state=RANDOM_STATE).fit(x)
    centroids = normalize_rows(np.asarray(km.cluster_centers_))
    scores = np.asarray(x @ centroids.T)
    return Assignment(km.labels_.astype(int), scores, centroids, np.zeros(n, bool), km.n_iter_)

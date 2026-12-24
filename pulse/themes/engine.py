"""Theme engine: embed, seed-guided assign, and label reviews into at most `max_themes` themes."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from pulse.config import SeedTheme, ThemeSettings
from pulse.models import Review, Theme
from pulse.themes.cluster import (
    Assignment,
    keyword_scores,
    seed_guided_assign,
    unsupervised_assign,
)
from pulse.themes.embed import Matrix, embed, normalize_rows
from pulse.themes.label import (
    class_keyphrases,
    describe,
    representatives,
    share_round,
    truncate_words,
)

OTHER_LABEL = "Other"


@dataclass
class ThemeRunInfo:
    backend: str = "none"
    mode: str = "empty"
    iterations: int = 0
    no_signal: int = 0
    dropped_empty: list[str] = field(default_factory=list)


def seed_text(seed: SeedTheme) -> str:
    return " ".join([seed.label, seed.description, *seed.keywords])


def _centroid(x: Matrix, idx: np.ndarray) -> np.ndarray:
    return normalize_rows(np.asarray(x[idx].mean(axis=0)).reshape(1, -1))[0]


def build_themes(
    reviews: list[Review], settings: ThemeSettings, cache_dir: Path | None = None
) -> tuple[list[Theme], ThemeRunInfo]:
    info = ThemeRunInfo()
    if not reviews:
        return [], info

    texts = [r.text_clean for r in reviews]
    ids = [r.review_id for r in reviews]
    ratings = np.array([r.rating for r in reviews], dtype=float)
    seeds = settings.seeds

    emb = embed(texts, ids, [seed_text(s) for s in seeds], settings.backend,
                settings.embedding_model, cache_dir)
    info.backend = emb.backend
    x = emb.reviews

    labels_cfg: list[tuple[str, str]]
    if seeds:
        use_other = len(seeds) < settings.max_themes
        refine = len(reviews) >= settings.min_reviews_for_refine
        assignment = seed_guided_assign(
            x,
            emb.seeds,
            keyword_scores(texts, [s.keywords for s in seeds]),
            ratings,
            keyword_weight=settings.keyword_weight,
            seed_anchor=settings.seed_anchor,
            refine_iters=settings.refine_iters if refine else 0,
            min_similarity=settings.min_similarity,
            other_index=len(seeds) if use_other else None,
        )
        info.mode = "seed_guided" if refine else "seed_only"
        labels_cfg = [(s.label, s.description) for s in seeds]
        if use_other:
            labels_cfg.append((OTHER_LABEL, "Reviews that match none of the seed themes."))
    else:
        assignment = unsupervised_assign(x, settings.max_themes)
        info.mode = "kmeans"
        labels_cfg = []

    info.iterations = assignment.iterations
    info.no_signal = int(assignment.no_signal.sum())
    themes = _to_themes(reviews, x, ratings, assignment, labels_cfg, settings, info)
    return themes, info


def _to_themes(
    reviews: list[Review],
    x: Matrix,
    ratings: np.ndarray,
    assignment: Assignment,
    labels_cfg: list[tuple[str, str]],
    settings: ThemeSettings,
    info: ThemeRunInfo,
) -> list[Theme]:
    n = len(reviews)
    k = max(len(labels_cfg), int(assignment.labels.max()) + 1)
    keyphrases = class_keyphrases(
        [r.text_clean for r in reviews], assignment.labels, k, settings.description_keywords
    )

    themes: list[Theme] = []
    for j in range(k):
        member_idx = np.flatnonzero(assignment.labels == j)
        label, seed_desc = labels_cfg[j] if j < len(labels_cfg) else ("", "")
        if member_idx.size == 0:
            if label:
                info.dropped_empty.append(label)
            continue

        centroid = _centroid(x, member_idx)
        closeness = np.asarray(x @ centroid).ravel()
        ordered = member_idx[np.argsort(-closeness[member_idx], kind="stable")]
        avg = float(ratings[member_idx].mean())
        phrases = keyphrases[j]
        if not label:
            label = " / ".join(p.title() for p in phrases[:2]) or f"Theme {j + 1}"
        reps = representatives(member_idx, closeness, ratings, settings.representatives)

        themes.append(Theme(
            theme_id=f"T{j + 1}",
            label=label,
            description=describe(phrases, avg, truncate_words(seed_desc)),
            review_ids=[reviews[i].review_id for i in ordered],
            size=int(member_idx.size),
            share=share_round(int(member_idx.size), n),
            avg_rating=round(avg, 2),
            keywords=phrases,
            representative_ids=[reviews[i].review_id for i in reps],
        ))
    return themes

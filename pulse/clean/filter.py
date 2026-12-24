"""Window filtering, quality filtering (min words, English-only), and exact + near dedup."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from sklearn.feature_extraction.text import TfidfVectorizer

from pulse.models import Review

# Word tokens: sequences of Unicode letters/digits (excludes pure punctuation & emoji).
_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)


def word_count(text: str) -> int:
    return len(_WORD_RE.findall(text))


def is_emoji_only(text: str) -> bool:
    return word_count(text) == 0


@dataclass
class FilterStats:
    input: int = 0
    out_of_window: int = 0
    non_english_dropped: int = 0
    empty_or_emoji: int = 0
    too_short: int = 0
    exact_dups: int = 0
    near_dups: int = 0
    kept: int = 0
    non_english: int = 0
    by_rating: dict[int, int] = field(default_factory=dict)
    by_week: dict[str, int] = field(default_factory=dict)


def _near_dedup(reviews: list[Review], threshold: float) -> tuple[list[Review], int]:
    """Drop near-duplicate reviews whose TF-IDF cosine similarity exceeds `threshold`."""
    if len(reviews) < 2 or threshold >= 1.0:
        return reviews, 0

    texts = [r.text_clean.lower() for r in reviews]
    try:
        matrix = TfidfVectorizer(ngram_range=(1, 2), min_df=1).fit_transform(texts)
    except ValueError:
        return reviews, 0

    # Compute similarity in chunks to keep memory small even for 10k+ reviews.
    n = len(reviews)
    dropped: set[int] = set()
    chunk = 500
    for start in range(0, n, chunk):
        end = min(start + chunk, n)
        sim = (matrix[start:end] @ matrix.T).tocoo()
        for r_off, c, val in zip(sim.row, sim.col, sim.data, strict=True):
            i = start + int(r_off)
            j = int(c)
            if j <= i or val <= threshold:
                continue
            if i not in dropped:
                dropped.add(j)

    kept = [r for idx, r in enumerate(reviews) if idx not in dropped]
    return kept, len(dropped)


def filter_reviews(
    reviews: list[Review],
    since: date,
    until: date,
    min_words: int = 8,
    near_dedup_threshold: float = 0.95,
    english_only: bool = True,
) -> tuple[list[Review], FilterStats]:
    """Filter reviews by date window, language, minimum word count, and dedup."""
    stats = FilterStats(input=len(reviews))
    seen_exact: set[tuple[str, str]] = set()
    candidates: list[Review] = []

    for r in reviews:
        if not since <= r.review_date <= until:
            stats.out_of_window += 1
            continue

        wc = word_count(r.text_clean)
        if wc == 0:
            stats.empty_or_emoji += 1
            continue

        if english_only and r.lang != "en":
            stats.non_english_dropped += 1
            continue

        if wc < min_words:
            stats.too_short += 1
            continue

        key = (r.store, r.text_clean.lower())
        if key in seen_exact:
            stats.exact_dups += 1
            continue
        seen_exact.add(key)
        candidates.append(r)

    kept, near_dups = _near_dedup(candidates, near_dedup_threshold)
    stats.near_dups = near_dups
    stats.kept = len(kept)

    for r in kept:
        if r.lang != "en":
            stats.non_english += 1
        stats.by_rating[r.rating] = stats.by_rating.get(r.rating, 0) + 1
        stats.by_week[r.week] = stats.by_week.get(r.week, 0) + 1

    return kept, stats

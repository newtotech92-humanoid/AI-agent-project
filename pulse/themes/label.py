"""LLM-free theme labeling: c-TF-IDF keyphrases, short descriptions, representative reviews."""

from __future__ import annotations

import math

import numpy as np
from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, CountVectorizer

from pulse.themes.embed import prep_text
from pulse.themes.tone import sentiment

MAX_DESCRIPTION_WORDS = 20

DOMAIN_STOP_WORDS = frozenset({
    "groww", "app", "apps", "application", "please", "pls", "plz", "use", "using", "used",
    "just", "like", "really", "very", "good", "bad", "nice", "best", "worst", "great", "ok",
    "okay", "also", "get", "got", "even", "will", "can", "one", "dont", "don", "doesn",
    "didn", "isn", "im", "ive", "thing", "things", "time", "times", "make", "need", "want",
    "know", "people", "much", "many", "lot", "experience", "think", "give", "still",
    "user", "users",
    # common Hinglish fillers
    "hai", "ho", "nahi", "nhi", "ka", "ki", "ke", "se", "me", "mein", "bhi", "ye", "ko",
    "kya", "aur", "toh", "kar", "raha", "rha", "hi", "bahut", "bhut",
})


def _vectorizer(min_df: int) -> CountVectorizer:
    return CountVectorizer(
        preprocessor=prep_text,
        ngram_range=(1, 2),
        min_df=min_df,
        stop_words=sorted(ENGLISH_STOP_WORDS | DOMAIN_STOP_WORDS),
        token_pattern=r"(?u)\b[a-z][a-z&]+\b",
    )


def _add_phrase(chosen: list[str], term: str) -> None:
    """Add `term`, preferring the longer phrase when it overlaps an already chosen one."""
    words = set(term.split())
    for i, c in enumerate(chosen):
        cw = set(c.split())
        if words <= cw:
            return
        if cw <= words:
            chosen[i] = term
            # The longer phrase may now subsume other chosen terms too.
            chosen[:] = [t for j, t in enumerate(chosen) if j == i or not set(t.split()) <= words]
            return
    chosen.append(term)


def class_keyphrases(texts: list[str], labels: np.ndarray, k: int, top: int) -> list[list[str]]:
    """Top distinguishing phrases per class using class-based TF-IDF (as in BERTopic)."""
    if not texts:
        return [[] for _ in range(k)]
    try:
        counts = _vectorizer(2 if len(texts) >= 20 else 1).fit(texts)
    except ValueError:
        return [[] for _ in range(k)]
    vocab = counts.get_feature_names_out()
    x = counts.transform(texts)

    class_tf = np.vstack([
        np.asarray(x[np.flatnonzero(labels == j)].sum(axis=0)).ravel() for j in range(k)
    ]).astype(float)
    totals = class_tf.sum(axis=1, keepdims=True)
    totals[totals == 0] = 1.0
    tf = class_tf / totals
    avg_words = class_tf.sum() / max(k, 1)
    idf = np.log1p(avg_words / np.maximum(class_tf.sum(axis=0), 1.0))
    ctfidf = tf * idf

    out: list[list[str]] = []
    for j in range(k):
        chosen: list[str] = []
        for idx in np.argsort(-ctfidf[j])[: top * 10]:
            if ctfidf[j, idx] <= 0:
                break
            _add_phrase(chosen, str(vocab[idx]))
            if len(chosen) >= top and all(" " in c for c in chosen):
                break
        out.append(chosen[:top])
    return out


def _join(terms: list[str]) -> str:
    if len(terms) <= 1:
        return "".join(terms)
    return ", ".join(terms[:-1]) + " and " + terms[-1]


def truncate_words(text: str, limit: int = MAX_DESCRIPTION_WORDS) -> str:
    words = text.split()
    if len(words) <= limit:
        return text
    return " ".join(words[:limit]).rstrip(",;:") + "…"


def describe(keyphrases: list[str], avg_rating: float, fallback: str) -> str:
    """One line, at most 20 words, grounded in this week's reviews."""
    terms = list(keyphrases)
    while terms:
        text = f"Users mention {_join(terms)}; {sentiment(avg_rating)} feedback."
        if len(text.split()) <= MAX_DESCRIPTION_WORDS:
            return text
        terms.pop()
    return truncate_words(fallback or f"{sentiment(avg_rating).capitalize()} feedback.")


def representatives(
    member_idx: np.ndarray, closeness: np.ndarray, ratings: np.ndarray, n: int
) -> list[int]:
    """Up to `n` members nearest the centroid, stratified across 1-3★ and 4-5★ reviews.

    Each rating band gets slots proportional to its share of the theme (at least one if present).
    """
    if member_idx.size == 0:
        return []
    order = member_idx[np.argsort(-closeness[member_idx], kind="stable")]
    low = [i for i in order if ratings[i] <= 3]
    high = [i for i in order if ratings[i] >= 4]
    n = min(n, member_idx.size)
    n_low = round(n * len(low) / member_idx.size)
    if low and high:
        n_low = min(max(n_low, 1), n - 1)
    n_low = min(n_low, len(low))
    n_high = min(n - n_low, len(high))
    n_low = min(n - n_high, len(low))
    picked = set(low[:n_low]) | set(high[:n_high])
    return [int(i) for i in order if i in picked]


def share_round(size: int, total: int) -> float:
    return 0.0 if total == 0 else math.floor(size / total * 10000) / 10000

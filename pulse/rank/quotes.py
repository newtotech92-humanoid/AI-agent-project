"""Verbatim quote selection: one quote per top theme, always an exact substring of a review."""

from __future__ import annotations

import re
from dataclasses import dataclass

from pulse.config import QuoteSettings
from pulse.models import Quote, Review, Theme
from pulse.rank.score import is_other

_SENTENCE = re.compile(r"[^.!?\n]+[.!?]*")
_PLACEHOLDER = re.compile(r"\[[a-z_]+\]")


@dataclass(frozen=True)
class Candidate:
    review: Review
    snippet: str
    score: float


def sentence_spans(text: str) -> list[tuple[int, int]]:
    spans = []
    for m in _SENTENCE.finditer(text):
        start, end = m.start(), m.end()
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        if end > start:
            spans.append((start, end))
    return spans


def _keyword_hits(text: str, keywords: list[str]) -> int:
    low = text.lower()
    return sum(1 for k in keywords if k and k.lower() in low)


def best_snippet(text: str, keywords: list[str], max_chars: int) -> str:
    """The best contiguous run of sentences within `max_chars`, sliced straight from `text`.

    Prefers windows with more theme keywords, then longer ones. A single sentence longer than
    `max_chars` is cut at the last word boundary that fits.
    """
    text = text.strip()
    if len(text) <= max_chars:
        return text
    spans = sentence_spans(text)
    best: tuple[int, int, str] | None = None
    for i in range(len(spans)):
        for j in range(i, len(spans)):
            start, end = spans[i][0], spans[j][1]
            if end - start > max_chars:
                break
            snippet = text[start:end]
            key = (_keyword_hits(snippet, keywords), len(snippet))
            if best is None or key > best[:2]:
                best = (*key, snippet)
    if best is not None:
        return best[2]
    cut = text[:max_chars]
    space = cut.rfind(" ")
    return (cut[:space] if space > max_chars // 2 else cut).rstrip(" ,;:-")


def _sentiment_matches(rating: int, avg_rating: float) -> bool:
    if avg_rating <= 3.0:
        return rating <= 3
    if avg_rating >= 3.5:
        return rating >= 4
    return True


def _mostly_caps(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return len(letters) >= 10 and sum(c.isupper() for c in letters) / len(letters) > 0.6


def candidates(theme: Theme, reviews: dict[str, Review], qs: QuoteSettings) -> list[Candidate]:
    """Score the theme's nearest-centroid reviews (theme.review_ids is nearest-first)."""
    pool = [rid for rid in theme.review_ids[: qs.candidates] if rid in reviews]
    out = []
    for pos, rid in enumerate(pool):
        review = reviews[rid]
        snippet = best_snippet(review.text_clean, theme.keywords, qs.max_chars)
        if not snippet or snippet not in review.text_clean:
            continue
        s = 1.0 - pos / max(len(pool), 1)
        s += 1.0 if qs.min_chars <= len(snippet) <= qs.max_chars else 0.0
        s += 1.0 if _sentiment_matches(review.rating, theme.avg_rating) else 0.0
        s += 0.1 * min(_keyword_hits(snippet, theme.keywords), 3)
        s -= 0.5 if _PLACEHOLDER.search(snippet) else 0.0
        s -= 0.3 if _mostly_caps(snippet) else 0.0
        out.append(Candidate(review, snippet, s))
    return sorted(out, key=lambda c: -c.score)


def select_quote(theme: Theme, reviews: dict[str, Review], qs: QuoteSettings) -> Quote | None:
    for c in candidates(theme, reviews, qs):
        # Verbatim guarantee: never emit text that is not an exact substring of the review.
        if c.snippet in c.review.text_clean:
            return Quote(
                theme_id=theme.theme_id,
                review_id=c.review.review_id,
                text=c.snippet,
                rating=c.review.rating,
                store=c.review.store,
            )
    return None


def select_top_with_quotes(
    ranked: list[Theme], reviews: dict[str, Review], n: int, qs: QuoteSettings
) -> tuple[list[Theme], list[Quote]]:
    """Walk themes in rank order (skipping Other) and keep the first `n` that yield a quote."""
    top: list[Theme] = []
    quotes: list[Quote] = []
    for theme in ranked:
        if len(top) == n:
            break
        if is_other(theme):
            continue
        quote = select_quote(theme, reviews, qs)
        if quote is not None:
            top.append(theme)
            quotes.append(quote)
    return top, quotes

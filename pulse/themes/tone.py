"""Average-rating to tone rule, shared by theme labels and the dashboard (no heavy imports)."""

from __future__ import annotations


def sentiment(avg_rating: float) -> str:
    if avg_rating <= 2.5:
        return "mostly negative"
    if avg_rating >= 3.5:
        return "mostly positive"
    return "mixed"

"""Deterministic theme scoring: share, negativity and week-over-week growth."""

from __future__ import annotations

from pathlib import Path

from pulse.config import RankingWeights
from pulse.models import Theme
from pulse.themes.engine import OTHER_LABEL
from pulse.weeks import parse_week


def is_other(theme: Theme) -> bool:
    return theme.label.casefold() == OTHER_LABEL.casefold()


def previous_run_week(runs_dir: Path, week: str) -> str | None:
    """Latest earlier week under `runs_dir` that has a themes.json."""
    if not runs_dir.is_dir():
        return None
    earlier = []
    for d in runs_dir.iterdir():
        try:
            parse_week(d.name)
        except ValueError:
            continue
        # Zero-padded ISO weeks sort correctly as strings.
        if d.name < week and (d / "themes.json").is_file():
            earlier.append(d.name)
    return max(earlier) if earlier else None


def wow_growth(current: list[Theme], previous: list[Theme] | None) -> dict[str, float | None]:
    """Change in share (fraction points) per theme label; None when there is no previous run.

    A theme absent last week counts as growing from 0.
    """
    if previous is None:
        return {t.label: None for t in current}
    prev_share = {t.label.casefold(): t.share for t in previous}
    return {t.label: round(t.share - prev_share.get(t.label.casefold(), 0.0), 4) for t in current}


def score(theme: Theme, weights: RankingWeights) -> float:
    negativity = 1 - theme.avg_rating / 5
    growth = theme.wow_growth or 0.0
    return weights.share * theme.share + weights.negativity * negativity + weights.growth * growth


def rank_themes(
    themes: list[Theme], weights: RankingWeights, previous: list[Theme] | None = None
) -> list[Theme]:
    """Return copies of `themes` with wow_growth and score set, highest score first.

    Ties break by size (larger first), then theme_id.
    """
    growth = wow_growth(themes, previous)
    scored = []
    for t in themes:
        t = t.model_copy(update={"wow_growth": growth[t.label]})
        scored.append(t.model_copy(update={"score": round(score(t, weights), 6)}))
    return sorted(scored, key=lambda t: (-t.score, -t.size, t.theme_id))

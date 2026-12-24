"""Ingest stage: read enabled sources into ctx.state['raw_reviews'] (memory only)."""

from __future__ import annotations

from pathlib import Path

from pulse.config import AppConfig
from pulse.ingest.base import TabularExportSource
from pulse.ingest.file_source import FileSource
from pulse.ingest.play_export import PlayStoreExportSource
from pulse.logging_setup import get_logger
from pulse.orchestrator import RunContext, StageResult
from pulse.weeks import review_window

log = get_logger("pulse.ingest")

_SOURCE_TYPES: dict[str, type[TabularExportSource]] = {
    "play_export": PlayStoreExportSource,
    "file": FileSource,
}


class NoReviewsError(RuntimeError):
    pass


def build_sources(cfg: AppConfig, root: Path | None = None) -> list[TabularExportSource]:
    root = root or cfg.root
    return [_SOURCE_TYPES[s.type](s, root) for s in cfg.sources.sources if s.enabled]


def ingest(ctx: RunContext) -> StageResult:
    since, until = review_window(ctx.week, ctx.cfg.settings.window.weeks)
    sources = build_sources(ctx.cfg)

    raw = []
    counts: dict[str, int] = {}
    for src in sources:
        items = list(src.fetch(since, until))
        raw.extend(items)
        s = src.stats
        counts[f"{src.name}.files"] = s.files
        counts[f"{src.name}.rows"] = s.rows
        counts[f"{src.name}.accepted"] = len(items)
        counts[f"{src.name}.out_of_window"] = s.out_of_window
        counts[f"{src.name}.skipped"] = sum(s.skipped.values())

    if not raw:
        dirs = ", ".join(str(s.dir) for s in sources) or "<no enabled sources>"
        raise NoReviewsError(
            f"no reviews found between {since} and {until} in {dirs}; "
            "run `python -m pulse fetch` to download public Play Store reviews"
        )

    ctx.state["raw_reviews"] = raw
    dates = [r.review_date.date() for r in raw]
    counts["raw_reviews"] = len(raw)
    note = f"{len(raw)} reviews, {min(dates)}..{max(dates)} (window {since}..{until})"
    log.info("ingest done", extra={"reviews": len(raw), "window": f"{since}..{until}",
                                   "first": min(dates), "last": max(dates)})
    return StageResult(counts=counts, note=note)

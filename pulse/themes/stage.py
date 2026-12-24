"""Themes stage: group clean reviews into at most `max_themes` themes and save themes.json."""

from __future__ import annotations

from pulse.logging_setup import get_logger
from pulse.models import Review
from pulse.orchestrator import RunContext, StageResult
from pulse.themes.engine import build_themes

log = get_logger("pulse.themes")


def themes(ctx: RunContext) -> StageResult:
    reviews = ctx.store.load_list("reviews.clean.jsonl", Review)
    settings = ctx.cfg.settings.themes
    cache_dir = ctx.cfg.resolve(ctx.cfg.settings.paths.runs_dir) / ".cache" / "embeddings"

    result, info = build_themes(reviews, settings, cache_dir)
    ctx.store.save("themes.json", result)

    counts: dict[str, int] = {
        "reviews": len(reviews),
        "themes": len(result),
        "no_signal": info.no_signal,
        "iterations": info.iterations,
    }
    for t in result:
        counts[f"size.{t.theme_id}"] = t.size

    note = f"{len(result)} themes via {info.mode} ({info.backend}), no LLM"
    if info.dropped_empty:
        note += f"; empty seeds dropped: {', '.join(info.dropped_empty)}"
    log.info("themes done", extra={"themes": len(result), "backend": info.backend,
                                   "mode": info.mode})
    return StageResult(counts=counts, note=note)

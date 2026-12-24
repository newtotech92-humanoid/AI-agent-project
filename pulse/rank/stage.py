"""Rank stage: score themes, pick the top themes and one verbatim quote for each."""

from __future__ import annotations

from pulse.logging_setup import get_logger
from pulse.models import Ranking, Review, Theme
from pulse.orchestrator import PipelineError, RunContext, StageResult
from pulse.rank.quotes import select_top_with_quotes
from pulse.rank.score import previous_run_week, rank_themes
from pulse.store.run_store import RunStore

log = get_logger("pulse.rank")


def rank(ctx: RunContext) -> StageResult:
    settings = ctx.cfg.settings
    themes = ctx.store.load_list("themes.json", Theme)
    reviews = {r.review_id: r for r in ctx.store.load_list("reviews.clean.jsonl", Review)}

    runs_dir = ctx.cfg.resolve(settings.paths.runs_dir)
    prev_week = previous_run_week(runs_dir, ctx.week)
    previous = (
        RunStore(runs_dir, prev_week).load_list("themes.json", Theme) if prev_week else None
    )

    ranked = rank_themes(themes, settings.ranking.weights, previous)
    n = min(settings.themes.top_n, settings.pulse.quotes)
    top, quotes = select_top_with_quotes(ranked, reviews, n, settings.pulse.quote)
    if len(quotes) < n:
        raise PipelineError(
            f"only {len(quotes)} of {n} top themes have a valid verbatim quote "
            f"({len(themes)} themes available)"
        )

    ranking = Ranking(
        themes=ranked, top_theme_ids=[t.theme_id for t in top], previous_week=prev_week
    )
    ctx.store.save("ranking.json", ranking)
    ctx.store.save("quotes.json", quotes)

    skipped = [t.theme_id for t in ranked[: ranked.index(top[-1]) + 1] if t not in top]
    note = f"top: {', '.join(f'{t.theme_id} {t.label}' for t in top)}"
    note += f"; wow vs {prev_week}" if prev_week else "; no previous run for wow growth"
    if skipped:
        note += f"; skipped: {', '.join(skipped)}"
    log.info("rank done", extra={"top": ranking.top_theme_ids, "previous_week": prev_week})
    return StageResult(
        counts={"themes": len(ranked), "top": len(top), "quotes": len(quotes)}, note=note
    )

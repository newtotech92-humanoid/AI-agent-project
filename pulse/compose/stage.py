"""Compose stage: render the one-page pulse (pulse.md) within the word budget."""

from __future__ import annotations

from pulse.compose.render import ComposeInput, compose
from pulse.logging_setup import get_logger
from pulse.models import ActionIdea, Quote, Ranking, Review, Theme
from pulse.orchestrator import RunContext, StageResult
from pulse.store.run_store import RunStore
from pulse.weeks import review_window

log = get_logger("pulse.compose")


def _avg(reviews: list[Review]) -> float:
    return sum(r.rating for r in reviews) / len(reviews) if reviews else 0.0


def compose_stage(ctx: RunContext) -> StageResult:
    settings = ctx.cfg.settings
    ranking = ctx.store.load("ranking.json", Ranking)
    by_id = {t.theme_id: t for t in ranking.themes}
    top = [by_id[tid] for tid in ranking.top_theme_ids]
    quotes = ctx.store.load_list("quotes.json", Quote)
    actions = ctx.store.load_list("actions.json", ActionIdea)
    reviews = ctx.store.load_list("reviews.clean.jsonl", Review)
    themes_total = len(ctx.store.load_list("themes.json", Theme))

    avg = _avg(reviews)
    delta = None
    if ranking.previous_week:
        prev = RunStore(ctx.cfg.resolve(settings.paths.runs_dir), ranking.previous_week)
        if prev.exists("reviews.clean.jsonl"):
            prev_reviews = prev.load_list("reviews.clean.jsonl", Review)
            if prev_reviews:
                delta = round(avg - _avg(prev_reviews), 1)

    inp = ComposeInput(
        week=ctx.week,
        period=ctx.period,
        window=review_window(ctx.week, settings.window.weeks),
        themes=top,
        quotes=quotes,
        actions=actions,
        reviews=len(reviews),
        avg_rating=avg,
        avg_rating_delta=delta,
        themes_total=themes_total,
        title=settings.publish.doc_title,
    )
    pulse, steps = compose(
        inp, ctx.cfg.resolve(settings.paths.templates_dir), settings.pulse.max_words
    )
    ctx.store.save("pulse.md", pulse.markdown)
    ctx.store.save("pulse.json", pulse)

    note = f"{pulse.word_count}/{settings.pulse.max_words} words"
    if steps:
        note += f"; shortened: {steps[-1]}"
    log.info("compose done", extra={"words": pulse.word_count, "shortening": steps})
    return StageResult(counts={"words": pulse.word_count, "shortening_steps": len(steps)},
                       note=note)

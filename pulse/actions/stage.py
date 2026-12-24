"""Actions stage: generate exactly N grounded action ideas for the top themes."""

from __future__ import annotations

from pulse.actions.generate import generate_actions
from pulse.llm.gateway import LLMGateway
from pulse.logging_setup import get_logger
from pulse.models import Ranking, Review
from pulse.orchestrator import RunContext, StageResult

log = get_logger("pulse.actions")

PROMPT_FILE = "actions.v2.md"


def make_gateway(ctx: RunContext) -> LLMGateway:
    settings = ctx.cfg.settings
    return LLMGateway(settings.llm, ctx.cfg.resolve(settings.paths.runs_dir) / ".cache" / "llm")


def actions(ctx: RunContext) -> StageResult:
    settings = ctx.cfg.settings
    ranking = ctx.store.load("ranking.json", Ranking)
    by_id = {t.theme_id: t for t in ranking.themes}
    top = [by_id[tid] for tid in ranking.top_theme_ids]
    reviews = {r.review_id: r for r in ctx.store.load_list("reviews.clean.jsonl", Review)}

    gateway = make_gateway(ctx)
    ideas, version = generate_actions(
        gateway,
        top,
        reviews,
        prompt_path=ctx.cfg.resolve(settings.paths.prompts_dir) / PROMPT_FILE,
        week=ctx.week,
        n=settings.pulse.actions,
        max_words=settings.pulse.max_action_words,
        snippets_per_theme=settings.pulse.snippets_per_theme,
    )
    ctx.store.save("actions.json", ideas)

    usage = gateway.usage
    log.info("actions done", extra={"actions": len(ideas), "prompt_version": version,
                                    "model": settings.llm.model, **usage.as_counts("")})
    return StageResult(
        counts={"actions": len(ideas), **usage.as_counts()},
        note=f"{len(ideas)} ideas via {settings.llm.provider}/{settings.llm.model} "
             f"({version}{', cached' if usage.cache_hits and not usage.calls else ''})",
        versions={"prompt.actions": version, "llm.model": settings.llm.model},
    )

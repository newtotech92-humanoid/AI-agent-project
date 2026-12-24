"""Validate stage: run all pre-publish validators, save validation.json, stop on any failure."""

from __future__ import annotations

from pulse.logging_setup import get_logger
from pulse.models import Pulse, Review, Theme
from pulse.orchestrator import PipelineError, RunContext, StageResult
from pulse.validate.validators import ValidationContext, run_validators

log = get_logger("pulse.validate")


def validate(ctx: RunContext) -> StageResult:
    s = ctx.cfg.settings
    vctx = ValidationContext(
        pulse=ctx.store.load("pulse.json", Pulse),
        all_themes=ctx.store.load_list("themes.json", Theme),
        reviews={r.review_id: r for r in ctx.store.load_list("reviews.clean.jsonl", Review)},
        max_themes=s.themes.max_themes,
        top_n=s.themes.top_n,
        quotes=s.pulse.quotes,
        actions=s.pulse.actions,
        max_words=s.pulse.max_words,
        max_action_words=s.pulse.max_action_words,
    )
    report = run_validators(vctx)
    ctx.store.save("validation.json", report)

    failed = [r for r in report.results if not r.passed]
    for r in failed:
        log.error("validator failed", extra={"validator": r.name, "errors": r.errors})
    if failed:
        details = "; ".join(f"{r.name}: {' | '.join(r.errors)}" for r in failed)
        raise PipelineError(f"validation failed, publishing blocked: {details}")

    log.info("validation passed", extra={"validators": len(report.results)})
    return StageResult(
        counts={"validators": len(report.results), "failed": 0},
        note=f"all {len(report.results)} validators passed",
    )

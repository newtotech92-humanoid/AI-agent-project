"""Clean stage: normalize, scrub PII, filter (window + min words + dedup), save clean JSONL."""

from __future__ import annotations

from pulse.clean.filter import filter_reviews
from pulse.clean.normalize import normalize_review
from pulse.logging_setup import get_logger
from pulse.models import RawReview, Review
from pulse.orchestrator import PipelineError, RunContext, StageResult
from pulse.weeks import review_window

log = get_logger("pulse.clean")


def clean(ctx: RunContext) -> StageResult:
    raw: list[RawReview] | None = ctx.state.get("raw_reviews")
    if raw is None:
        raise PipelineError("clean stage requires raw_reviews in memory; run from 'ingest'")

    clean_cfg = ctx.cfg.settings.clean
    since, until = review_window(ctx.week, ctx.cfg.settings.window.weeks)

    normalized: list[Review] = []
    missing_rating = 0
    total_pii_redactions = 0
    for item in raw:
        rev = normalize_review(
            item,
            use_ner=clean_cfg.use_ner,
            remove_emojis=clean_cfg.strip_emojis,
        )
        if rev is None:
            missing_rating += 1
            continue
        total_pii_redactions += rev.pii_redactions
        normalized.append(rev)

    kept, stats = filter_reviews(
        normalized,
        since=since,
        until=until,
        min_words=clean_cfg.min_words,
        near_dedup_threshold=clean_cfg.near_dedup_threshold,
        english_only=clean_cfg.english_only,
    )
    if not kept:
        raise PipelineError(
            f"all {len(raw)} reviews were filtered out (out_of_window={stats.out_of_window}, "
            f"too_short={stats.too_short}, non_english={stats.non_english_dropped}, "
            f"dups={stats.exact_dups + stats.near_dups}, missing_rating={missing_rating}); "
            "check the source files or relax clean.min_words / clean.english_only"
        )

    ctx.store.save("reviews.clean.jsonl", kept)
    # Drop raw reviews from memory once cleaned so nothing downstream can touch them.
    ctx.state.pop("raw_reviews", None)

    counts: dict[str, int] = {
        "input": len(raw),
        "missing_rating": missing_rating,
        "out_of_window": stats.out_of_window,
        "empty_or_emoji": stats.empty_or_emoji,
        "non_english_dropped": stats.non_english_dropped,
        "too_short": stats.too_short,
        "exact_dups": stats.exact_dups,
        "near_dups": stats.near_dups,
        "kept": stats.kept,
        "non_english": stats.non_english,
        "pii_redactions": total_pii_redactions,
    }
    for rating, n in sorted(stats.by_rating.items()):
        counts[f"rating.{rating}"] = n
    for wk, n in sorted(stats.by_week.items()):
        counts[f"week.{wk}"] = n

    note = (
        f"{stats.kept}/{len(raw)} kept (min_words={clean_cfg.min_words}, "
        f"non_en_dropped={stats.non_english_dropped}, "
        f"pii_redactions={total_pii_redactions}, dups={stats.exact_dups + stats.near_dups})"
    )
    log.info("clean done", extra={"kept": stats.kept, "input": len(raw),
                                  "pii_redactions": total_pii_redactions})
    return StageResult(counts=counts, note=note)

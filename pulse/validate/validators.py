"""Pre-publish validators. Any failure blocks publishing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pulse.clean.pii import detect_pii
from pulse.compose.render import count_words
from pulse.models import Pulse, Review, Theme, ValidationReport, ValidationResult
from pulse.rank.score import is_other


@dataclass
class ValidationContext:
    pulse: Pulse
    all_themes: list[Theme]
    reviews: dict[str, Review]
    max_themes: int = 5
    top_n: int = 3
    quotes: int = 3
    actions: int = 3
    max_words: int = 250
    max_action_words: int = 25


class Validator(Protocol):
    name: str

    def check(self, ctx: ValidationContext) -> list[str]: ...


class ThemeCountValidator:
    name = "ThemeCountValidator"

    def check(self, ctx: ValidationContext) -> list[str]:
        errors = []
        if len(ctx.all_themes) > ctx.max_themes:
            errors.append(f"{len(ctx.all_themes)} themes exceed the limit of {ctx.max_themes}")
        shown = ctx.pulse.top_themes
        if len(shown) != ctx.top_n:
            errors.append(f"pulse shows {len(shown)} themes; expected exactly {ctx.top_n}")
        known = {t.theme_id for t in ctx.all_themes}
        for t in shown:
            if t.theme_id not in known:
                errors.append(f"shown theme {t.theme_id} is not in themes.json")
            if is_other(t):
                errors.append(f"'{t.label}' must not be shown in the top themes")
            if f"**{t.label}**" not in ctx.pulse.markdown:
                errors.append(f"theme '{t.label}' is missing from the rendered pulse")
        if len({t.theme_id for t in shown}) != len(shown):
            errors.append("duplicate themes in the top themes")
        return errors


class QuoteVerbatimValidator:
    name = "QuoteVerbatimValidator"

    def check(self, ctx: ValidationContext) -> list[str]:
        errors = []
        quotes = ctx.pulse.quotes
        if len(quotes) != ctx.quotes:
            errors.append(f"pulse has {len(quotes)} quotes; expected exactly {ctx.quotes}")
        shown_ids = {t.theme_id for t in ctx.pulse.top_themes}
        for i, q in enumerate(quotes, 1):
            review = ctx.reviews.get(q.review_id)
            if review is None:
                errors.append(f"quote {i}: source review {q.review_id[:12]} not found")
                continue
            if not q.text.strip() or q.text not in review.text_clean:
                errors.append(f"quote {i} is not an exact substring of its source review")
            if q.rating != review.rating:
                errors.append(f"quote {i}: rating {q.rating} does not match source "
                              f"({review.rating})")
            if f'"{q.text}"' not in ctx.pulse.markdown:
                errors.append(f"quote {i} does not appear verbatim in the rendered pulse")
            if q.theme_id not in shown_ids:
                errors.append(f"quote {i} belongs to theme {q.theme_id}, which is not shown")
        if len({q.review_id for q in quotes}) != len(quotes):
            errors.append("the same review is quoted more than once")
        return errors


class ActionValidator:
    name = "ActionValidator"

    def check(self, ctx: ValidationContext) -> list[str]:
        errors = []
        actions = ctx.pulse.actions
        if len(actions) != ctx.actions:
            errors.append(f"pulse has {len(actions)} action ideas; expected exactly {ctx.actions}")
        shown_ids = {t.theme_id for t in ctx.pulse.top_themes}
        for i, a in enumerate(actions, 1):
            bad = [t for t in a.theme_ids if t not in shown_ids]
            if not a.theme_ids or bad:
                errors.append(f"action {i} references themes not shown in the pulse: "
                              f"{bad or 'none'}")
            words = len(a.text.split())
            if words > ctx.max_action_words:
                errors.append(f"action {i} has {words} words; max is {ctx.max_action_words}")
            if a.text not in ctx.pulse.markdown:
                errors.append(f"action {i} is missing from the rendered pulse")
        return errors


class LengthValidator:
    name = "LengthValidator"

    def check(self, ctx: ValidationContext) -> list[str]:
        words = count_words(ctx.pulse.markdown)
        errors = []
        if words > ctx.max_words:
            errors.append(f"body has {words} words; max is {ctx.max_words}")
        if words != ctx.pulse.word_count:
            errors.append(f"recorded word_count {ctx.pulse.word_count} != recount {words}")
        return errors


class PiiValidator:
    name = "PiiValidator"

    def check(self, ctx: ValidationContext) -> list[str]:
        hits = detect_pii(ctx.pulse.markdown)
        return [f"possible PII in the rendered pulse: {', '.join(hits)}"] if hits else []


DEFAULT_VALIDATORS: tuple[Validator, ...] = (
    ThemeCountValidator(),
    QuoteVerbatimValidator(),
    ActionValidator(),
    LengthValidator(),
    PiiValidator(),
)


def run_validators(
    ctx: ValidationContext, validators: tuple[Validator, ...] = DEFAULT_VALIDATORS
) -> ValidationReport:
    results = []
    for v in validators:
        errors = v.check(ctx)
        results.append(ValidationResult(name=v.name, passed=not errors, errors=errors))
    return ValidationReport(
        week=ctx.pulse.week, passed=all(r.passed for r in results), results=results
    )

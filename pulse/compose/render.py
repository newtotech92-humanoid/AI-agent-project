"""Render the one-page pulse and fit it into the word budget without touching quotes."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from pulse.models import ActionIdea, Pulse, Quote, Theme
from pulse.themes.label import truncate_words

TEMPLATE = "pulse.md.j2"

_LIST_MARKER = re.compile(r"^\s*(?:\d+\.|[-*•])\s+")
_WORD = re.compile(r"\w", re.UNICODE)

# Shortening order when over budget: theme descriptions first (0 = drop), then action ideas.
DESCRIPTION_LIMITS: tuple[int | None, ...] = (None, 15, 12, 10, 8, 6, 0)
ACTION_LIMITS: tuple[int | None, ...] = (None, 20, 16, 12, 10)


@dataclass
class ComposeInput:
    week: str
    period: tuple[date, date]
    window: tuple[date, date]
    themes: list[Theme]
    quotes: list[Quote]
    actions: list[ActionIdea]
    reviews: int
    avg_rating: float
    avg_rating_delta: float | None = None
    themes_total: int = 0
    title: str = "Groww Weekly Review Pulse"
    extra_stats: dict[str, Any] = field(default_factory=dict)


def count_words(markdown: str) -> int:
    """Words in the body: excludes the title line, list markers and pure-symbol tokens."""
    lines = markdown.splitlines()
    body = lines[1:] if lines and lines[0].startswith("# ") else lines
    total = 0
    for line in body:
        line = _LIST_MARKER.sub("", line.lstrip("#"))
        total += sum(1 for tok in line.split() if _WORD.search(tok))
    return total


def date_range_label(start: date, end: date) -> str:
    if start.year != end.year:
        return f"{start:%b} {start.day}, {start.year}–{end:%b} {end.day}, {end.year}"
    if start.month == end.month:
        return f"{start:%b} {start.day}–{end.day}"
    return f"{start:%b} {start.day}–{end:%b} {end.day}"


def _refs(theme_ids: list[str], positions: dict[str, int]) -> str:
    nums = sorted(positions[t] for t in theme_ids if t in positions)
    if len(nums) == 1:
        return f"Theme {nums[0]}"
    return "Themes " + ", ".join(str(n) for n in nums)


def _env(template_dir: Path) -> Environment:
    return Environment(
        loader=FileSystemLoader(str(template_dir)),
        undefined=StrictUndefined,
        autoescape=False,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )


def shortened(
    inp: ComposeInput, description_words: int | None, action_words: int | None
) -> tuple[list[Theme], list[ActionIdea]]:
    """Themes and actions as they will be displayed at a given shortening level."""
    themes = []
    for t in inp.themes:
        desc = t.description
        if description_words == 0:
            desc = ""
        elif description_words is not None:
            desc = truncate_words(desc, description_words)
        themes.append(t.model_copy(update={"description": desc}))
    actions = [
        a if action_words is None
        else a.model_copy(update={"text": truncate_words(a.text, action_words)})
        for a in inp.actions
    ]
    return themes, actions


def render(
    inp: ComposeInput,
    template_dir: Path,
    description_words: int | None = None,
    action_words: int | None = None,
) -> str:
    positions = {t.theme_id: i for i, t in enumerate(inp.themes, 1)}
    themes, shown_actions = shortened(inp, description_words, action_words)
    actions = [{"text": a.text, "refs": _refs(a.theme_ids, positions)} for a in shown_actions]
    delta = inp.avg_rating_delta
    md = _env(template_dir).get_template(TEMPLATE).render(
        title=inp.title,
        week=inp.week,
        period_label=date_range_label(*inp.period),
        window_label=date_range_label(*inp.window),
        stats={"reviews": inp.reviews, "avg_rating": inp.avg_rating, "avg_rating_delta": delta},
        delta_label=(f"{'+' if delta > 0 else '−' if delta < 0 else '±'}{abs(delta):.1f}"
                     if delta is not None else ""),
        themes=themes,
        quotes=inp.quotes,
        actions=actions,
    )
    return re.sub(r"\n{3,}", "\n\n", md).strip() + "\n"


def compose(inp: ComposeInput, template_dir: Path, max_words: int) -> tuple[Pulse, list[str]]:
    """Render, then shorten descriptions and actions until within `max_words`.

    Returns (pulse, applied_steps). Quotes are never edited; if the budget still can't be met
    the over-length pulse is returned and the LengthValidator blocks publishing.
    """
    steps: list[str] = []
    levels = [(d, None) for d in DESCRIPTION_LIMITS] + [(0, a) for a in ACTION_LIMITS[1:]]
    md, words = "", 0
    desc_words: int | None = None
    action_words: int | None = None
    for desc_words, action_words in levels:
        md = render(inp, template_dir, desc_words, action_words)
        words = count_words(md)
        if desc_words is not None or action_words is not None:
            steps.append(f"descriptions<={desc_words}w"
                         + (f", actions<={action_words}w" if action_words else ""))
        if words <= max_words:
            break

    shown_themes, shown_actions = shortened(inp, desc_words, action_words)
    pulse = Pulse(
        week=inp.week,
        period=inp.period,
        stats={
            "reviews": inp.reviews,
            "avg_rating": round(inp.avg_rating, 2),
            "avg_rating_delta": inp.avg_rating_delta,
            "themes_total": inp.themes_total,
            "window": [inp.window[0].isoformat(), inp.window[1].isoformat()],
            **inp.extra_stats,
        },
        top_themes=shown_themes,
        quotes=inp.quotes,
        actions=shown_actions,
        markdown=md,
        word_count=words,
    )
    return pulse, steps

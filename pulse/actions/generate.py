"""Action idea generation: exactly N grounded ideas for the top themes, via the LLM gateway."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from jinja2 import Environment, StrictUndefined
from pydantic import BaseModel, ConfigDict

from pulse.llm.gateway import LLMGateway
from pulse.models import ActionIdea, Review, Theme
from pulse.rank.quotes import best_snippet

_SECTION = re.compile(r"^##\s*(system|user)\s*$", re.IGNORECASE | re.MULTILINE)
_DASHES = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u00ad": ""})


class _ActionsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actions: list[ActionIdea]


def load_prompt(path: Path) -> tuple[str, str, str]:
    """Return (version, system_template, user_template) from a versioned prompt file."""
    text = path.read_text(encoding="utf-8")
    parts = _SECTION.split(text)
    sections = {parts[i].lower(): parts[i + 1].strip() for i in range(1, len(parts) - 1, 2)}
    if not {"system", "user"} <= sections.keys():
        raise ValueError(f"{path.name}: needs '## system' and '## user' sections")
    return path.stem, sections["system"], sections["user"]


def response_schema(theme_ids: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "actions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "theme_ids": {"type": "array", "items": {"type": "string",
                                                                  "enum": theme_ids}},
                    },
                    "required": ["text", "theme_ids"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["actions"],
        "additionalProperties": False,
    }


def build_input(
    top: list[Theme], reviews: dict[str, Review], snippets_per_theme: int, max_chars: int = 250
) -> list[dict[str, Any]]:
    """Theme summaries plus rating-stratified, redacted snippets (representatives first)."""
    out = []
    for t in top:
        ids = list(dict.fromkeys(t.representative_ids + t.review_ids))
        snippets = []
        for rid in ids:
            if len(snippets) == snippets_per_theme:
                break
            r = reviews.get(rid)
            if r is not None:
                snippets.append({"rating": r.rating,
                                 "text": best_snippet(r.text_clean, t.keywords, max_chars)})
        out.append({
            "theme_id": t.theme_id,
            "label": t.label,
            "description": t.description,
            "reviews": t.size,
            "share_pct": round(t.share * 100, 1),
            "avg_rating": t.avg_rating,
            "keywords": t.keywords,
            "snippets": snippets,
        })
    return out


def validate_actions(data: Any, top_ids: list[str], n: int, max_words: int) -> list[ActionIdea]:
    parsed = _ActionsOut.model_validate(data)
    errors = []
    if len(parsed.actions) != n:
        errors.append(f"expected exactly {n} actions, got {len(parsed.actions)}")
    seen = set()
    cleaned = []
    for i, a in enumerate(parsed.actions, 1):
        text = " ".join(a.text.translate(_DASHES).split())
        words = len(text.split())
        if not text:
            errors.append(f"action {i} is empty")
        if words > max_words:
            errors.append(f"action {i} has {words} words; max is {max_words}")
        if text.casefold() in seen:
            errors.append(f"action {i} duplicates another action")
        seen.add(text.casefold())
        bad = [tid for tid in a.theme_ids if tid not in top_ids]
        if bad:
            errors.append(f"action {i} references unknown theme_ids {bad}; allowed: {top_ids}")
        cleaned.append(ActionIdea(text=text, theme_ids=list(dict.fromkeys(a.theme_ids))))
    if errors:
        raise ValueError("; ".join(errors))
    return cleaned


def generate_actions(
    gateway: LLMGateway,
    top: list[Theme],
    reviews: dict[str, Review],
    *,
    prompt_path: Path,
    week: str,
    n: int = 3,
    max_words: int = 25,
    snippets_per_theme: int = 8,
) -> tuple[list[ActionIdea], str]:
    """Return (actions, prompt_version)."""
    version, system_t, user_t = load_prompt(prompt_path)
    top_ids = [t.theme_id for t in top]
    env = Environment(undefined=StrictUndefined, autoescape=False, keep_trailing_newline=True)
    ctx = {
        "n": n,
        "max_words": max_words,
        "theme_ids": top_ids,
        "week": week,
        "themes_json": json.dumps(build_input(top, reviews, snippets_per_theme),
                                  indent=2, ensure_ascii=False),
    }
    actions = gateway.complete_json(
        system=env.from_string(system_t).render(ctx),
        user=env.from_string(user_t).render(ctx),
        schema_name="action_ideas",
        schema=response_schema(top_ids),
        prompt_version=version,
        validate=lambda data: validate_actions(data, top_ids, n, max_words),
    )
    return actions, version

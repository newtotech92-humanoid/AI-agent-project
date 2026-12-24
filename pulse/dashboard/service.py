"""Dashboard data and actions.

Reads one week's saved artifacts (pulse.json, ranking.json, validation.json, publish.json) and
turns them into what the page shows. The two buttons each run one publish step:

- save_to_doc: appends the week's section to the Google Doc (MCP `docs.append`).
- create_draft: creates a Gmail draft (MCP `create_gmail_draft`). It never sends.

Nothing returned from here contains an email address or the email body.

Week artifacts are read from `PULSE_RUNS_DIR` when set (the read-only snapshot bundled on
Vercel), otherwise from `settings.paths.runs_dir`. Publish records go through
`pulse.dashboard.state` (Redis on Vercel, publish.json locally).
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from pulse.config import AppConfig
from pulse.dashboard.state import PublishState, StateBusy, state_for
from pulse.logging_setup import get_logger
from pulse.mcp.publish import publish_doc, publish_email
from pulse.models import PublishRecord, Pulse, Ranking, ValidationReport
from pulse.store.run_store import RunStore
from pulse.themes.tone import sentiment
from pulse.weeks import parse_week

log = get_logger("pulse.dashboard")

TEAMS = ("Product", "Engineering", "Support")
TONES = {
    "mostly positive": ("Mostly positive", "bg-success-container text-on-success-container",
                        "bg-light-primary"),
    "mixed": ("Mixed", "bg-warning-container text-on-warning-container", "bg-warning"),
    "mostly negative": ("Mostly negative", "bg-light-error-container text-light-on-error-container",
                        "bg-light-error"),
}


class DashboardError(Exception):
    """A refusal the user can act on (validation failed, doc not saved yet, draft mode off)."""


@dataclass
class WeekData:
    store: RunStore
    pulse: Pulse
    ranking: Ranking
    validation: ValidationReport | None
    publish: PublishRecord | None


def runs_dir(cfg: AppConfig) -> Path:
    override = os.getenv("PULSE_RUNS_DIR", "").strip()
    return cfg.resolve(Path(override) if override else cfg.settings.paths.runs_dir)


def list_weeks(cfg: AppConfig) -> list[str]:
    """Weeks that have a pulse, newest first."""
    root = runs_dir(cfg)
    if not root.is_dir():
        return []
    weeks = []
    for d in root.iterdir():
        try:
            parse_week(d.name)
        except ValueError:
            continue
        if (d / "pulse.json").is_file():
            weeks.append(d.name)
    return sorted(weeks, reverse=True)


def load_week(cfg: AppConfig, week: str, with_publish: bool = True) -> WeekData | None:
    """Load a week's artifacts, or None if the week has no pulse yet. ValueError for a bad id."""
    parse_week(week)
    root = runs_dir(cfg)
    if not (root / week / "pulse.json").is_file() or not (root / week / "ranking.json").is_file():
        return None
    store = RunStore(root, week, create=False)
    validation = (
        store.load("validation.json", ValidationReport) if store.exists("validation.json") else None
    )
    return WeekData(
        store=store,
        pulse=store.load("pulse.json", Pulse),
        ranking=store.load("ranking.json", Ranking),
        validation=validation,
        publish=state_for(root).load(week) if with_publish else None,
    )


def run_publish_step(cfg: AppConfig, week: str, step: str) -> PublishRecord:
    """Run one publish step ("doc" or "draft") for a week and save its publish record.

    Already-done steps return the saved record without calling MCP again. A per-week lock stops
    a double click (or a second browser tab) from appending the doc section twice.
    """
    if step not in ("doc", "draft"):
        raise DashboardError(f"unknown publish step '{step}'")
    state = state_for(runs_dir(cfg))
    try:
        with state.lock(week):
            return _run_locked(cfg, week, step, state)
    except StateBusy as e:
        raise DashboardError("Another publish is in progress. Try again in a minute.") from e


def _run_locked(cfg: AppConfig, week: str, step: str, state: PublishState) -> PublishRecord:
    data = load_week(cfg, week)
    if data is None:
        raise DashboardError(f"No pulse for {week} yet. Run the pipeline for this week first.")
    if data.validation is None or not data.validation.passed:
        raise DashboardError("Fix validation issues before publishing.")
    previous = data.publish
    markdown = data.store.load_text("pulse.md")

    if step == "doc":
        if previous and previous.doc_status == "done":
            return previous
        record = asyncio.run(publish_doc(cfg, week, markdown, previous))
    else:
        mode = cfg.settings.publish.email_mode
        if mode != "draft":
            # publish_email would send in "send" mode. This dashboard must never send.
            raise DashboardError(
                f"Draft mode is off (email_mode is '{mode}'). "
                "This dashboard only creates drafts."
            )
        if previous is None or previous.doc_status != "done":
            raise DashboardError("Save to Google Doc first.")
        if previous.email_status == "done":
            return previous
        record = asyncio.run(publish_email(cfg, week, markdown, previous))

    state.save(record)
    log.info("publish step finished", extra={"week": week, "step": step, "status": record.status})
    return record


# ---- view model -----------------------------------------------------------------------------

def period_label(start: date, end: date) -> str:
    if start.year == end.year and start.month == end.month:
        return f"{start:%b} {start.day}–{end.day}"
    return f"{start:%b} {start.day} – {end:%b} {end.day}"


def _when(ts: datetime | None, tz: str) -> str | None:
    if ts is None:
        return None
    local = ts.astimezone(ZoneInfo(tz))
    return f"{local:%b} {local.day}, {local:%I:%M %p}"


def _split_action(text: str) -> tuple[str, str]:
    head, sep, rest = text.partition(":")
    if sep and head.strip() in TEAMS:
        body = rest.strip()
        return head.strip(), body[:1].upper() + body[1:]
    return "General", text


def _publish_view(
    cfg: AppConfig, data: WeekData | None, passed: bool, read_only: bool = False
) -> dict[str, Any]:
    tz = cfg.settings.app.timezone
    record = data.publish if data else None
    mode = cfg.settings.publish.email_mode
    last_error = record.errors[-1] if record and record.errors else None
    ro_reason = "Read-only deployment. Publish locally."

    doc_done = bool(record and record.doc_status == "done")
    if doc_done:
        doc = {"state": "done", "when": _when(record.doc_published_at, tz), "url": record.doc_url}
    elif read_only:
        doc = {"state": "disabled", "reason": ro_reason}
    elif record and record.doc_status == "failed":
        doc = {"state": "error", "error": last_error}
    else:
        doc = {"state": "ready"}

    if record and record.email_status == "done":
        draft = {"state": "done", "when": _when(record.email_published_at, tz)}
    elif read_only:
        draft = {"state": "disabled", "reason": ro_reason}
    elif mode != "draft":
        draft = {
            "state": "disabled",
            "reason": f"Draft mode is off (email_mode is '{mode}'). Drafts can't be created here.",
        }
    elif not passed:
        draft = {"state": "disabled", "reason": "Fix validation issues before publishing."}
    elif not doc_done:
        draft = {"state": "locked"}
    elif record and record.email_status == "failed":
        draft = {"state": "error", "error": last_error}
    else:
        draft = {"state": "ready"}

    return {"doc": doc, "draft": draft}


def build_view(cfg: AppConfig, week: str | None, read_only: bool = False) -> dict[str, Any]:
    """Everything the dashboard template needs for one week (or no week)."""
    weeks = []
    for w in list_weeks(cfg):
        wd = load_week(cfg, w, with_publish=False)
        if wd is None:
            continue
        passed = bool(wd.validation and wd.validation.passed)
        label = f"{w} · {period_label(*wd.pulse.period)}"
        weeks.append({"id": w, "label": label if passed else f"{label} (Validation failed)"})

    view: dict[str, Any] = {
        "week": week,
        "weeks": weeks,
        "has_pulse": False,
        "recipient_configured": bool(cfg.recipient),
        "email_mode": cfg.settings.publish.email_mode,
    }
    data = load_week(cfg, week) if week else None
    if data is None:
        return view

    pulse, ranking = data.pulse, data.ranking
    passed = bool(data.validation and data.validation.passed)
    failed = [r.name for r in data.validation.results if not r.passed] if data.validation else []
    stats = pulse.stats
    window = [date.fromisoformat(d) for d in stats.get("window", [])]
    avg = stats.get("avg_rating")
    top_rank = {tid: i + 1 for i, tid in enumerate(ranking.top_theme_ids)}
    by_id = {t.theme_id: t for t in ranking.themes}

    def tone_of(avg_rating: float) -> tuple[str, str, str]:
        return TONES[sentiment(avg_rating)]

    top_themes = []
    for t in pulse.top_themes:
        label, tone_cls, bar_cls = tone_of(t.avg_rating)
        rank = top_rank.get(t.theme_id, len(top_themes) + 1)
        top_themes.append({
            "rank": rank,
            "anchor": f"theme-{rank}",
            "label": t.label,
            "share": round(t.share * 100),
            "avg": f"{t.avg_rating:.1f}",
            "tone": label,
            "tone_class": tone_cls,
            "bar_class": bar_cls,
            "description": t.description,
        })

    all_themes = []
    for t in ranking.themes:
        growth = t.wow_growth
        direction = None
        if growth:
            direction = "up" if growth > 0 else "down"
        all_themes.append({
            "label": t.label,
            "share": round(t.share * 100),
            "avg": f"{t.avg_rating:.1f}",
            "change": None if growth is None else f"{growth * 100:+.1f} pts",
            "change_dir": direction,
            "count": t.size,
            "top": t.theme_id in top_rank,
        })

    quotes = [{
        "text": q.text,
        "rating": q.rating,
        "theme": by_id[q.theme_id].label if q.theme_id in by_id else "",
    } for q in pulse.quotes]

    actions = []
    for i, a in enumerate(pulse.actions, start=1):
        team, body = _split_action(a.text)
        primary = a.theme_ids[0] if a.theme_ids else None
        theme = by_id.get(primary) if primary else None
        actions.append({
            "n": i,
            "team": team,
            "text": body,
            "theme": theme.label if theme else None,
            "anchor": f"theme-{top_rank[primary]}" if primary in top_rank else None,
        })

    view.update({
        "has_pulse": True,
        "week_label": f"{week} · {period_label(*pulse.period)}",
        "period": period_label(*pulse.period),
        "validation": {"passed": passed, "failed": failed},
        "stats": {
            "reviews": f"{stats.get('reviews', 0):,}",
            "rating": "—" if avg is None else f"{avg:.1f}",
            "window": f"{window[0]:%b} {window[0].day} – {window[1]:%b} {window[1].day}"
            if len(window) == 2 else "—",
            "length": f"{pulse.word_count} / {cfg.settings.pulse.max_words} words",
        },
        "top_themes": top_themes,
        "all_themes": all_themes,
        "quotes": quotes,
        "actions": actions,
    })
    view.update(_publish_view(cfg, data, passed, read_only=read_only))
    return view

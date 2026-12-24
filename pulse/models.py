"""Typed data contracts passed between pipeline stages."""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Store = Literal["play"]
SourceType = Literal["play", "file"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RawReview(_Model):
    """A review as read from a public export, before cleaning. Never persisted to runs/."""

    source: SourceType
    external_id: str | None = None
    rating: int | None = None
    title: str | None = None
    text: str
    review_date: datetime
    app_version: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class Review(_Model):
    """A normalized, PII-redacted review."""

    review_id: str
    store: Store = "play"
    rating: int = Field(ge=1, le=5)
    title_clean: str | None = None
    text_clean: str
    review_date: date
    week: str
    lang: str = "und"
    app_version: str | None = None
    pii_redactions: int = Field(0, ge=0)

    @staticmethod
    def make_id(source: str, external_id: str | None, text: str) -> str:
        key = f"{source}:{external_id}" if external_id else f"{source}:{text}"
        return hashlib.sha1(key.encode("utf-8")).hexdigest()


class Theme(_Model):
    theme_id: str = Field(pattern=r"^T[1-5]$")
    label: str
    description: str
    review_ids: list[str] = Field(default_factory=list)
    """Ordered by closeness to the theme centroid, nearest first."""
    size: int = Field(0, ge=0)
    share: float = Field(0.0, ge=0, le=1)
    avg_rating: float = Field(0.0, ge=0, le=5)
    keywords: list[str] = Field(default_factory=list)
    representative_ids: list[str] = Field(default_factory=list)
    """Rating-stratified reviews nearest the centroid (both 1-3★ and 4-5★ when present)."""
    wow_growth: float | None = None
    score: float = 0.0


class Ranking(_Model):
    """Scored themes (highest first) and the top themes chosen for the pulse."""

    themes: list[Theme]
    top_theme_ids: list[str]
    previous_week: str | None = None


class Quote(_Model):
    theme_id: str
    review_id: str
    text: str
    rating: int = Field(ge=1, le=5)
    store: Store = "play"


class ActionIdea(_Model):
    text: str
    theme_ids: list[str] = Field(min_length=1)


class Pulse(_Model):
    week: str
    period: tuple[date, date]
    stats: dict[str, Any] = Field(default_factory=dict)
    top_themes: list[Theme]
    quotes: list[Quote]
    actions: list[ActionIdea]
    markdown: str
    word_count: int = Field(ge=0)


class ValidationResult(_Model):
    name: str
    passed: bool
    errors: list[str] = Field(default_factory=list)


class ValidationReport(_Model):
    week: str
    passed: bool
    results: list[ValidationResult]


PublishStatus = Literal["Published", "PartiallyPublished", "Failed"]
StepStatus = Literal["pending", "done", "skipped", "failed"]


class PublishRecord(_Model):
    """Idempotency record for publishing; re-runs only redo steps that are not `done`."""

    week: str
    status: PublishStatus = "Failed"
    content_hash: str = ""
    doc_status: StepStatus = "pending"
    doc_id: str | None = None
    doc_url: str | None = None
    doc_published_at: datetime | None = None
    email_mode: Literal["draft", "send", "off"] = "draft"
    email_status: StepStatus = "pending"
    email_to: str | None = None
    draft_id: str | None = None
    message_id: str | None = None
    thread_id: str | None = None
    email_published_at: datetime | None = None
    errors: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


StageStatus = Literal["pending", "running", "ok", "skipped", "reused", "failed"]
RunStatus = Literal["running", "ok", "failed"]


class StageRecord(_Model):
    status: StageStatus = "pending"
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_ms: int | None = None
    outputs: list[str] = Field(default_factory=list)
    counts: dict[str, int] = Field(default_factory=dict)
    note: str | None = None
    error: str | None = None


class Manifest(_Model):
    week: str
    period: tuple[date, date]
    status: RunStatus = "running"
    dry_run: bool = False
    from_stage: str | None = None
    created_at: datetime
    updated_at: datetime
    config_hash: str
    versions: dict[str, str] = Field(default_factory=dict)
    stages: dict[str, StageRecord] = Field(default_factory=dict)
    summary: dict[str, int | float | str] = Field(default_factory=dict)
    """Run totals: durations, review/theme counts, LLM tokens and estimated cost."""

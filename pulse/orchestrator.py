"""Runs pipeline stages in order and records their status in runs/<week>/manifest.json."""

from __future__ import annotations

import hashlib
import json
import platform
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Literal

from pulse import __version__
from pulse.config import AppConfig
from pulse.logging_setup import get_logger
from pulse.models import Manifest, StageRecord
from pulse.store.run_store import RunStore
from pulse.weeks import week_range

log = get_logger("pulse.orchestrator")


@dataclass
class RunContext:
    cfg: AppConfig
    week: str
    period: tuple[date, date]
    store: RunStore
    dry_run: bool = False
    state: dict[str, Any] = field(default_factory=dict)
    """In-memory hand-off between stages for data that must not be persisted (e.g. raw reviews)."""


@dataclass
class StageResult:
    status: Literal["ok", "skipped"] = "ok"
    counts: dict[str, int] = field(default_factory=dict)
    note: str | None = None


StageFn = Callable[[RunContext], StageResult | None]


@dataclass(frozen=True)
class Stage:
    name: str
    fn: StageFn
    outputs: tuple[str, ...] = ()
    publishes: bool = False


class PipelineError(Exception):
    pass


class ResumeError(PipelineError):
    pass


class StageFailed(PipelineError):
    def __init__(self, stage: str, cause: BaseException):
        super().__init__(f"stage '{stage}' failed: {cause}")
        self.stage = stage
        self.cause = cause


def _now() -> datetime:
    return datetime.now(UTC)


def config_hash(cfg: AppConfig) -> str:
    payload = json.dumps(cfg.model_dump(mode="json", exclude={"root"}), sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


class Orchestrator:
    def __init__(self, cfg: AppConfig):
        self.cfg = cfg
        self._stages: list[Stage] = []

    def register(
        self, name: str, fn: StageFn, outputs: tuple[str, ...] = (), publishes: bool = False
    ) -> None:
        if any(s.name == name for s in self._stages):
            raise ValueError(f"stage '{name}' already registered")
        self._stages.append(Stage(name, fn, tuple(outputs), publishes))

    @property
    def stage_names(self) -> list[str]:
        return [s.name for s in self._stages]

    def run(self, week: str, dry_run: bool = False, from_stage: str | None = None) -> Manifest:
        if from_stage is not None and from_stage not in self.stage_names:
            raise ValueError(f"unknown stage '{from_stage}'")

        store = RunStore(self.cfg.resolve(self.cfg.settings.paths.runs_dir), week)
        ctx = RunContext(self.cfg, week, week_range(week), store, dry_run)
        start_idx = self.stage_names.index(from_stage) if from_stage else 0

        now = _now()
        manifest = Manifest(
            week=week,
            period=ctx.period,
            dry_run=dry_run,
            from_stage=from_stage,
            created_at=now,
            updated_at=now,
            config_hash=config_hash(self.cfg),
            versions={"pulse": __version__, "python": platform.python_version()},
            stages={s.name: StageRecord(outputs=list(s.outputs)) for s in self._stages},
        )

        self._check_resumable(store, start_idx, manifest)
        store.save_manifest(manifest)
        log.info("run started", extra={"week": week, "dry_run": dry_run, "from_stage": from_stage})

        for stage in self._stages[start_idx:]:
            record = manifest.stages[stage.name]
            if stage.publishes and dry_run:
                record.status, record.note = "skipped", "dry run"
                self._save(store, manifest)
                log.info("stage skipped", extra={"stage": stage.name, "reason": "dry run"})
                continue
            self._run_stage(stage, ctx, record, store, manifest)

        manifest.status = "ok"
        self._save(store, manifest)
        log.info("run finished", extra={"week": week, "status": manifest.status})
        return manifest

    def _check_resumable(self, store: RunStore, start_idx: int, manifest: Manifest) -> None:
        for stage in self._stages[:start_idx]:
            missing = [o for o in stage.outputs if not store.exists(o)]
            if missing:
                raise ResumeError(
                    f"cannot resume: stage '{stage.name}' outputs missing {missing}; "
                    "run the earlier stages first"
                )
            record = manifest.stages[stage.name]
            record.status = "reused" if stage.outputs else "skipped"
            record.note = "before --from-stage"

    def _run_stage(
        self,
        stage: Stage,
        ctx: RunContext,
        record: StageRecord,
        store: RunStore,
        manifest: Manifest,
    ) -> None:
        record.status, record.started_at = "running", _now()
        self._save(store, manifest)
        t0 = time.perf_counter()
        try:
            result = stage.fn(ctx) or StageResult()
            if result.status == "ok":
                missing = [o for o in stage.outputs if not store.exists(o)]
                if missing:
                    raise PipelineError(f"declared outputs not written: {missing}")
        except Exception as e:
            record.status, record.error = "failed", f"{type(e).__name__}: {e}"
            self._finish(record, t0)
            manifest.status = "failed"
            self._save(store, manifest)
            log.error("stage failed", extra={"stage": stage.name, "error": record.error})
            raise StageFailed(stage.name, e) from e

        record.status, record.counts, record.note = result.status, result.counts, result.note
        self._finish(record, t0)
        self._save(store, manifest)
        log.info(
            "stage finished",
            extra={"stage": stage.name, "status": record.status, "ms": record.duration_ms,
                   "counts": record.counts, "note": record.note},
        )

    @staticmethod
    def _finish(record: StageRecord, t0: float) -> None:
        record.finished_at = _now()
        record.duration_ms = int((time.perf_counter() - t0) * 1000)

    @staticmethod
    def _save(store: RunStore, manifest: Manifest) -> None:
        manifest.updated_at = _now()
        store.save_manifest(manifest)


def _not_implemented(ctx: RunContext) -> StageResult:
    return StageResult(status="skipped", note="not implemented yet")


DEFAULT_STAGES: tuple[tuple[str, tuple[str, ...], bool], ...] = (
    ("ingest", (), False),
    ("clean", ("reviews.clean.jsonl",), False),
    ("themes", ("themes.json",), False),
    ("rank", ("ranking.json", "quotes.json"), False),
    ("actions", ("actions.json",), False),
    ("compose", ("pulse.md", "pulse.json"), False),
    ("validate", ("validation.json",), False),
    ("publish", ("publish.json",), True),
)

STAGE_NAMES: tuple[str, ...] = tuple(name for name, _, _ in DEFAULT_STAGES)


def build_pipeline(cfg: AppConfig, impls: dict[str, StageFn] | None = None) -> Orchestrator:
    """Register the default stages, using `impls` where provided and no-op stubs otherwise."""
    impls = impls or {}
    unknown = set(impls) - set(STAGE_NAMES)
    if unknown:
        raise ValueError(f"unknown stages: {sorted(unknown)}")
    orch = Orchestrator(cfg)
    for name, outputs, publishes in DEFAULT_STAGES:
        orch.register(name, impls.get(name, _not_implemented), outputs, publishes)
    return orch

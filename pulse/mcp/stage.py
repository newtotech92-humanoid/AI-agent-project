"""Publish stage: push the validated pulse to Google Docs and Gmail via MCP."""

from __future__ import annotations

import asyncio

from pulse.logging_setup import get_logger
from pulse.mcp.publish import publish
from pulse.models import PublishRecord, ValidationReport
from pulse.orchestrator import PipelineError, RunContext, StageResult

log = get_logger("pulse.publish")


def publish_stage(ctx: RunContext) -> StageResult:
    report = ctx.store.load("validation.json", ValidationReport)
    if not report.passed:
        raise PipelineError("validation.json did not pass; refusing to publish")
    markdown = ctx.store.load_text("pulse.md")
    previous = (
        ctx.store.load("publish.json", PublishRecord) if ctx.store.exists("publish.json") else None
    )
    if previous and previous.week != ctx.week:
        previous = None

    record = asyncio.run(publish(ctx.cfg, ctx.week, markdown, previous))
    ctx.store.save("publish.json", record)

    note = f"{record.status}: doc {record.doc_status}, email {record.email_status}"
    if record.status != "Published":
        raise PipelineError(f"{note}; {' | '.join(record.errors)}")
    log.info("published", extra={"doc_url": record.doc_url, "email": record.email_status})
    return StageResult(counts={"doc": int(record.doc_status == "done"),
                               "email": int(record.email_status == "done")},
                       note=f"{note}; {record.doc_url}")

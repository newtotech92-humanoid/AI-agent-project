"""Publish the validated pulse via MCP only: append to the rolling Google Doc, then email.

Idempotent through `publish.json`: a step marked `done` is never repeated, so a re-run after
a partial failure only retries what failed (e.g. the email, not the doc append).
"""

from __future__ import annotations

import hashlib
import os
import re
from contextlib import AsyncExitStack
from datetime import UTC, datetime
from typing import Any

from pulse.compose.docs_format import doc_section, email_body
from pulse.config import AppConfig
from pulse.logging_setup import get_logger
from pulse.mcp.client import MCPError, MCPSession, connect
from pulse.mcp.tool_map import has_action, resolve
from pulse.models import PublishRecord

log = get_logger("pulse.publish")

_DOC_ID = re.compile(r"/document/(?:u/\d+/)?d/([a-zA-Z0-9_-]{20,})")


def content_hash(markdown: str) -> str:
    return hashlib.sha256(markdown.encode("utf-8")).hexdigest()[:16]


def mask_email(addr: str) -> str:
    user, _, domain = addr.partition("@")
    return f"{user[:1]}***@{domain}" if domain else "***"


def doc_url_for(doc_id: str) -> str:
    return f"https://docs.google.com/document/d/{doc_id}/edit"


def _first(data: dict[str, Any], *keys: str) -> Any:
    for k in keys:
        if data.get(k):
            return data[k]
    return None


class _Sessions:
    """Opens at most one session per MCP server, lazily."""

    def __init__(self, cfg: AppConfig, stack: AsyncExitStack):
        self.cfg = cfg
        self.stack = stack
        self._open: dict[str, MCPSession] = {}

    async def get(self, server: str) -> MCPSession:
        if server not in self._open:
            if server not in self.cfg.mcp.mcpServers:
                raise MCPError(f"MCP server '{server}' is not configured in mcp.json")
            self._open[server] = await self.stack.enter_async_context(
                connect(server, self.cfg.mcp.mcpServers[server])
            )
        return self._open[server]

    async def call(self, action: str, logical_args: dict[str, Any]):
        call = resolve(self.cfg.tool_map, action, logical_args)
        session = await self.get(call.server)
        return await session.call(call.tool, call.arguments)

    async def available(self, action: str) -> bool:
        if not has_action(self.cfg.tool_map, action):
            return False
        m = self.cfg.tool_map.actions[action]
        return (await self.get(m.server)).has_tool(m.tool)


async def _find_doc(sessions: _Sessions, title: str) -> str:
    env = sessions.cfg.settings.publish.doc_id_env
    if not await sessions.available("docs.find"):
        raise MCPError(
            f"{env} is not set and the server cannot search Docs. Create a Google Doc named "
            f"'{title}', then put its URL or ID in .env as {env}=..."
        )
    res = await sessions.call("docs.find", {"query": title})
    for r in res.data.get("results", []):
        if str(r.get("title", "")).strip().casefold() == title.casefold():
            return str(r["document_id"])
    raise MCPError(f"no Google Doc titled '{title}' found; create it or set {env}")


async def _publish_doc(sessions: _Sessions, record: PublishRecord, markdown: str) -> None:
    pub = sessions.cfg.settings.publish
    if pub.doc_strategy != "rolling":
        raise MCPError("doc_strategy 'per_week' needs a docs.create tool, which the MCP server "
                       "does not provide; use 'rolling'")
    doc_ref = (os.getenv(pub.doc_id_env) or "").strip() or await _find_doc(sessions, pub.doc_title)
    res = await sessions.call("docs.append", {"document_id": doc_ref,
                                              "content": doc_section(markdown)})
    m = _DOC_ID.search(doc_ref)
    doc_id = _first(res.data, "document_id", "documentId") or (m.group(1) if m else doc_ref)
    record.doc_id = str(doc_id)
    record.doc_url = _first(res.data, "document_url", "url") or doc_url_for(record.doc_id)
    record.doc_status = "done"
    record.doc_published_at = datetime.now(UTC)
    log.info("doc published", extra={"doc_id": record.doc_id})


async def _publish_email(sessions: _Sessions, record: PublishRecord, markdown: str) -> None:
    cfg = sessions.cfg
    pub = cfg.settings.publish
    to = cfg.recipient
    if not to:
        raise MCPError(f"{pub.recipient_env} is not set in .env")
    action = "gmail.create_draft" if pub.email_mode == "draft" else "gmail.send"
    if not await sessions.available(action):
        if pub.email_mode == "draft":
            raise MCPError(
                "email_mode is 'draft' but the MCP server has no draft tool (only send_gmail). "
                "Add a create-draft tool to the server and map gmail.create_draft, or set "
                "publish.email_mode to 'send' (emails PULSE_RECIPIENT immediately) or 'off'."
            )
        raise MCPError(f"the MCP server has no tool mapped for {action}")

    res = await sessions.call(action, {
        "to": to,
        "subject": pub.subject_template.format(week=record.week),
        "body": email_body(markdown, record.doc_url),
    })
    record.email_to = mask_email(to)
    record.draft_id = _first(res.data, "draftId", "draft_id") if action.endswith("draft") else None
    record.message_id = _first(res.data, "messageId", "message_id", "id")
    record.thread_id = _first(res.data, "threadId", "thread_id")
    record.email_status = "done"
    record.email_published_at = datetime.now(UTC)
    log.info("email published", extra={"mode": pub.email_mode, "message_id": record.message_id})


def _final_status(record: PublishRecord) -> None:
    if record.doc_status != "done":
        record.status = "Failed"
    elif record.email_status in ("done", "skipped"):
        record.status = "Published"
    else:
        record.status = "PartiallyPublished"


async def _run_steps(cfg: AppConfig, week: str, markdown: str,
                     previous: PublishRecord | None, steps: tuple[str, ...]) -> PublishRecord:
    pub = cfg.settings.publish
    record = previous.model_copy(deep=True) if previous else PublishRecord(week=week)
    record.errors = []
    record.email_mode = pub.email_mode
    digest = content_hash(markdown)
    if record.doc_status == "done" and record.content_hash and record.content_hash != digest:
        record.notes.append(
            f"pulse changed since the doc was published ({record.content_hash} -> {digest}); "
            "the doc is append-only, so the earlier section was kept and not re-appended"
        )
    record.content_hash = record.content_hash if record.doc_status == "done" else digest
    if pub.email_mode == "off":
        record.email_status = "skipped"

    async with AsyncExitStack() as stack:
        sessions = _Sessions(cfg, stack)
        if "doc" in steps and record.doc_status != "done":
            try:
                await _publish_doc(sessions, record, markdown)
            except Exception as e:
                record.doc_status = "failed"
                record.errors.append(f"doc: {e}")
        if ("email" in steps and record.doc_status == "done"
                and record.email_status not in ("done", "skipped")):
            try:
                await _publish_email(sessions, record, markdown)
            except Exception as e:
                record.email_status = "failed"
                record.errors.append(f"email: {e}")

    _final_status(record)
    return record


async def publish(cfg: AppConfig, week: str, markdown: str,
                  previous: PublishRecord | None = None) -> PublishRecord:
    """Both steps, in order: doc append, then email. Used by the pipeline's publish stage."""
    return await _run_steps(cfg, week, markdown, previous, ("doc", "email"))


async def publish_doc(cfg: AppConfig, week: str, markdown: str,
                      previous: PublishRecord | None = None) -> PublishRecord:
    """Only the Google Doc append (dashboard "Save to Google Doc")."""
    return await _run_steps(cfg, week, markdown, previous, ("doc",))


async def publish_email(cfg: AppConfig, week: str, markdown: str,
                        previous: PublishRecord | None = None) -> PublishRecord:
    """Only the email step (dashboard "Create Gmail Draft"). Needs the doc step done first."""
    return await _run_steps(cfg, week, markdown, previous, ("email",))

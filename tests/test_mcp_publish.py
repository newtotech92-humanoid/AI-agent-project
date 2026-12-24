import asyncio
import json
import sys
from pathlib import Path

import pytest

from pulse.compose.docs_format import SEPARATOR, email_body, markdown_to_text
from pulse.config import MCPConfig, MCPServerConfig, ToolMap
from pulse.mcp.client import MCPError, connect, expand_env
from pulse.mcp.publish import publish
from pulse.mcp.tool_map import resolve
from pulse.models import PublishRecord, ValidationReport, ValidationResult
from pulse.orchestrator import StageFailed, build_pipeline
from pulse.stages import IMPLEMENTED
from pulse.store.run_store import RunStore

FAKE = Path(__file__).parent / "fakes" / "fake_mcp_server.py"
WEEK = "2026-W51"
DOC_URL = "https://docs.google.com/document/d/1FakeDocIdForTests_abcdefghijklmnop/edit"
MD = (
    "# Groww Weekly Review Pulse — Week 2026-W51 (Dec 14–20)\n\n"
    "Based on 100 Play Store reviews (Oct 12–Dec 20) · Avg rating: 3.0★\n\n"
    "## Top Themes\n\n1. **Payments** — 30% of reviews, 2.0★ — Users mention withdrawal.\n\n"
    "## What Users Said\n\n- \"Withdrawal **stuck** for days.\" — ★1, Play Store\n\n"
    "## Action Ideas\n\n1. Payments ops: show withdrawal ETA to cut tickets by 20%. (Theme 1)\n"
)


@pytest.fixture
def fake_server(tmp_path, monkeypatch):
    log = tmp_path / "calls.jsonl"
    log.touch()
    monkeypatch.setenv("FAKE_MCP_LOG", str(log))
    monkeypatch.setenv("PULSE_RECIPIENT", "me@example.com")
    monkeypatch.setenv("PULSE_DOC_ID", DOC_URL)
    for var in ("FAKE_MCP_FAIL", "FAKE_MCP_DRAFT", "FAKE_MCP_SEARCH"):
        monkeypatch.delenv(var, raising=False)

    def calls() -> list[dict]:
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    return calls


@pytest.fixture
def cfg(tmp_cfg):
    tmp_cfg.mcp = MCPConfig(mcpServers={"google-workspace": MCPServerConfig(
        transport="stdio", command=sys.executable, args=[str(FAKE)], timeout_seconds=30,
        connect_retries=1)})
    tmp_cfg.settings.publish.email_mode = "send"
    return tmp_cfg


def _publish(cfg, previous=None, md=MD) -> PublishRecord:
    return asyncio.run(publish(cfg, WEEK, md, previous))


def test_markdown_to_text_keeps_quotes_verbatim():
    text = markdown_to_text(MD)
    assert text.startswith("Groww Weekly Review Pulse — Week 2026-W51")
    assert "TOP THEMES" in text and "WHAT USERS SAID" in text
    assert "1. Payments — 30% of reviews" in text
    assert '• "Withdrawal **stuck** for days." — ★1, Play Store' in text
    assert "#" not in text
    assert email_body(MD, DOC_URL).rstrip().endswith(DOC_URL)


def test_tool_map_renames_args_and_adds_defaults(cfg):
    call = resolve(cfg.tool_map, "docs.append", {"document_id": "x", "content": "y"})
    assert (call.server, call.tool) == ("google-workspace", "append_to_google_doc")
    assert call.arguments == {"add_newline": True, "document_id": "x", "content": "y"}
    tm = ToolMap(actions={"docs.append": {"server": "s", "tool": "t", "args": {"content": "text"}},
                          "gmail.send": {"server": "s", "tool": "send"}})
    assert resolve(tm, "docs.append", {"content": "c"}).arguments == {"text": "c"}


def test_tool_map_requires_an_email_action():
    with pytest.raises(ValueError, match="at least one of"):
        ToolMap(actions={"docs.append": {"server": "s", "tool": "t"}})


def test_expand_env(monkeypatch):
    monkeypatch.setenv("MCP_API_KEY", "secret")
    assert expand_env("Bearer ${MCP_API_KEY}") == "Bearer secret"
    monkeypatch.delenv("MCP_API_KEY")
    with pytest.raises(MCPError, match="MCP_API_KEY is not set"):
        expand_env("Bearer ${MCP_API_KEY}")


def test_create_appends_doc_and_sends_email(cfg, fake_server):
    record = _publish(cfg)
    assert record.status == "Published", record.errors
    assert record.doc_url == DOC_URL
    assert record.message_id == "msg-123" and record.thread_id == "thr-456"
    assert record.email_to == "m***@example.com"

    calls = fake_server()
    assert [c["tool"] for c in calls] == ["append_to_google_doc", "send_gmail"]
    doc = calls[0]["args"]
    assert doc["document_id"] == DOC_URL
    assert doc["content"].startswith(SEPARATOR)
    assert '"Withdrawal **stuck** for days."' in doc["content"]
    mail = calls[1]["args"]
    assert mail["to"] == "me@example.com"
    assert mail["subject"] == "Groww Weekly Review Pulse — 2026-W51"
    assert DOC_URL in mail["body"] and mail["is_html"] is False


def test_rerun_does_not_duplicate(cfg, fake_server):
    first = _publish(cfg)
    second = _publish(cfg, previous=first)
    assert second.status == "Published"
    assert len(fake_server()) == 2, "a re-run must not append or send again"

    changed = _publish(cfg, previous=second, md=MD.replace("100", "101"))
    assert len(fake_server()) == 2
    assert any("append-only" in n for n in changed.notes)


def test_partial_failure_then_retry_only_email(cfg, fake_server, monkeypatch):
    monkeypatch.setenv("FAKE_MCP_FAIL", "send_gmail")
    partial = _publish(cfg)
    assert partial.status == "PartiallyPublished"
    assert partial.doc_status == "done" and partial.email_status == "failed"
    assert "injected failure" in partial.errors[0]

    monkeypatch.delenv("FAKE_MCP_FAIL")
    retried = _publish(cfg, previous=partial)
    assert retried.status == "Published" and retried.errors == []
    assert [c["tool"] for c in fake_server()] == [
        "append_to_google_doc", "send_gmail", "send_gmail"]


def test_doc_failure_skips_email(cfg, fake_server, monkeypatch):
    monkeypatch.setenv("FAKE_MCP_FAIL", "append_to_google_doc")
    record = _publish(cfg)
    assert record.status == "Failed"
    assert record.email_status == "pending"
    assert [c["tool"] for c in fake_server()] == ["append_to_google_doc"]


def test_draft_mode_without_draft_tool_fails_clearly(cfg, fake_server):
    cfg.settings.publish.email_mode = "draft"
    record = _publish(cfg)
    assert record.status == "PartiallyPublished"
    assert "no draft tool" in record.errors[0]
    assert [c["tool"] for c in fake_server()] == ["append_to_google_doc"]


def test_draft_mode_with_draft_tool(cfg, fake_server, monkeypatch):
    monkeypatch.setenv("FAKE_MCP_DRAFT", "1")
    cfg.settings.publish.email_mode = "draft"
    cfg.tool_map.actions["gmail.create_draft"] = cfg.tool_map.actions["gmail.send"].model_copy(
        update={"tool": "create_gmail_draft", "defaults": {}})
    record = _publish(cfg)
    assert record.status == "Published", record.errors
    assert record.draft_id == "draft-789"
    assert [c["tool"] for c in fake_server()] == ["append_to_google_doc", "create_gmail_draft"]


def test_email_off(cfg, fake_server):
    cfg.settings.publish.email_mode = "off"
    record = _publish(cfg)
    assert record.status == "Published" and record.email_status == "skipped"
    assert [c["tool"] for c in fake_server()] == ["append_to_google_doc"]


def test_finds_doc_by_title_when_no_doc_id(cfg, fake_server, monkeypatch):
    monkeypatch.delenv("PULSE_DOC_ID")
    monkeypatch.setenv("FAKE_MCP_SEARCH", "1")
    record = _publish(cfg)
    assert record.status == "Published", record.errors
    assert [c["tool"] for c in fake_server()][:2] == ["search_google_docs", "append_to_google_doc"]


def test_missing_doc_id_without_search_explains_setup(cfg, fake_server, monkeypatch):
    monkeypatch.delenv("PULSE_DOC_ID")
    record = _publish(cfg)
    assert record.status == "Failed"
    assert "PULSE_DOC_ID" in record.errors[0]


def test_connect_failure_is_retried_then_reported(tmp_path):
    bad = MCPServerConfig(transport="stdio", command=sys.executable,
                          args=[str(tmp_path / "missing.py")], timeout_seconds=10,
                          connect_retries=2)

    async def go():
        async with connect("broken", bad, backoff_seconds=0.01):
            pass

    with pytest.raises(MCPError, match="after 2 attempts"):
        asyncio.run(go())


def test_no_google_sdk_oauth_or_rest_code_in_pulse():
    forbidden = ("googleapiclient", "google.oauth2", "google_auth", "google.auth",
                 "oauth2client", "googleapis.com", "gmail.googleapis", "docs.googleapis")
    pulse_dir = Path(__file__).parent.parent / "pulse"
    offenders = [
        f"{p.relative_to(pulse_dir)}: {term}"
        for p in pulse_dir.rglob("*.py")
        for term in forbidden
        if term in p.read_text(encoding="utf-8")
    ]
    assert offenders == []


def test_publish_stage_runs_only_after_validation(cfg, fake_server):
    store = RunStore(cfg.root / "runs", WEEK)
    store.save("pulse.md", MD)
    store.save("validation.json", ValidationReport(
        week=WEEK, passed=False, results=[ValidationResult(name="X", passed=False)]))
    for name in ("reviews.clean.jsonl", "themes.json", "ranking.json", "quotes.json",
                 "actions.json", "pulse.json"):
        store.path(name).write_text("[]" if name.endswith("json") else "", encoding="utf-8")

    with pytest.raises(StageFailed, match="refusing to publish"):
        build_pipeline(cfg, IMPLEMENTED).run(WEEK, from_stage="publish")
    assert fake_server() == []

    store.save("validation.json", ValidationReport(week=WEEK, passed=True, results=[]))
    manifest = build_pipeline(cfg, IMPLEMENTED).run(WEEK, from_stage="publish")
    assert manifest.stages["publish"].status == "ok"
    assert store.load("publish.json", PublishRecord).status == "Published"
    assert len(fake_server()) == 2

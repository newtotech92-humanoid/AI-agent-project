import http.client
import json
import sys
import threading
from datetime import date
from pathlib import Path

import pytest

from pulse.config import MCPConfig, MCPServerConfig
from pulse.dashboard.server import DashboardServer
from pulse.dashboard.service import (
    DashboardError,
    build_view,
    list_weeks,
    load_week,
    run_publish_step,
)
from pulse.models import (
    ActionIdea,
    Pulse,
    Quote,
    Ranking,
    Theme,
    ValidationReport,
    ValidationResult,
)
from pulse.store.run_store import RunStore

FAKE = Path(__file__).parent / "fakes" / "fake_mcp_server.py"
WEEK = "2026-W51"
RECIPIENT = "secret.person@example.com"
DOC_URL = "https://docs.google.com/document/d/1FakeDocIdForTests_abcdefghijklmnop/edit"
MD = "# Groww Weekly Review Pulse — Week 2026-W51\n\n## Top Themes\n\n1. **Investing** — 42%.\n"


def _theme(tid: str, label: str, share: float, avg: float, size: int, growth=None) -> Theme:
    return Theme(theme_id=tid, label=label, description=f"Users mention {label.lower()}.",
                 size=size, share=share, avg_rating=avg, wow_growth=growth, score=0.5)


def make_week(cfg, week: str = WEEK, passed: bool = True, with_pulse: bool = True) -> None:
    """Write a small but valid set of run artifacts under cfg's runs/ directory."""
    runs = cfg.resolve(cfg.settings.paths.runs_dir)
    store = RunStore(runs, week)
    themes = [
        _theme("T5", "Investing Experience & UI", 0.42, 4.05, 541, growth=0.032),
        _theme("T1", "Trading, Orders & App Stability", 0.24, 2.63, 307, growth=-0.018),
        _theme("T3", "Customer Support & Resolution", 0.12, 1.98, 160, growth=None),
        _theme("T2", "Payments, Withdrawals & Charges", 0.14, 2.32, 185),
        _theme("T4", "Account, KYC & Login", 0.08, 1.97, 105),
    ]
    store.save("ranking.json", Ranking(themes=themes, top_theme_ids=["T5", "T1", "T3"]))
    store.save("validation.json", ValidationReport(week=week, passed=passed, results=[
        ValidationResult(name="LengthValidator", passed=passed,
                         errors=[] if passed else ["body has 260 words; max is 250"]),
    ]))
    if not with_pulse:
        return
    store.save("pulse.json", Pulse(
        week=week,
        period=(date(2026, 12, 14), date(2026, 12, 20)),
        stats={"reviews": 1298, "avg_rating": 3.05, "window": ["2026-10-12", "2026-12-20"]},
        top_themes=themes[:3],
        quotes=[
            Quote(theme_id="T5", review_id="a", text="Great app for <i>stocks</i>.", rating=5),
            Quote(theme_id="T3", review_id="b", text="Support never replied.", rating=1),
        ],
        actions=[
            ActionIdea(text="Product: redesign onboarding for new users.", theme_ids=["T5"]),
            ActionIdea(text="Refresh the status page for outages.", theme_ids=["T2"]),
        ],
        markdown=MD,
        word_count=229,
    ))
    (store.dir / "pulse.md").write_text(MD, encoding="utf-8")


@pytest.fixture
def fake_mcp(tmp_path, monkeypatch):
    log = tmp_path / "calls.jsonl"
    log.touch()
    monkeypatch.setenv("FAKE_MCP_LOG", str(log))
    monkeypatch.setenv("FAKE_MCP_DRAFT", "1")
    monkeypatch.delenv("FAKE_MCP_FAIL", raising=False)
    monkeypatch.setenv("PULSE_RECIPIENT", RECIPIENT)
    monkeypatch.setenv("PULSE_DOC_ID", DOC_URL)

    def calls() -> list[str]:
        return [json.loads(x)["tool"] for x in log.read_text(encoding="utf-8").splitlines()]

    return calls


@pytest.fixture
def cfg(tmp_cfg, fake_mcp):
    tmp_cfg.mcp = MCPConfig(mcpServers={"google-workspace": MCPServerConfig(
        transport="stdio", command=sys.executable, args=[str(FAKE)], timeout_seconds=30,
        connect_retries=1)})
    tmp_cfg.settings.publish.email_mode = "draft"
    return tmp_cfg


# ---- data and view ----------------------------------------------------------------------------

def test_list_weeks_only_includes_weeks_with_a_pulse(cfg):
    make_week(cfg, "2026-W50")
    make_week(cfg, "2026-W51")
    make_week(cfg, "2026-W49", with_pulse=False)
    assert list_weeks(cfg) == ["2026-W51", "2026-W50"]


def test_view_uses_saved_values(cfg):
    make_week(cfg)
    view = build_view(cfg, WEEK)
    assert view["has_pulse"] is True
    assert view["stats"] == {"reviews": "1,298", "rating": "3.0", "window": "Oct 12 – Dec 20",
                             "length": "229 / 250 words"}
    tones = [t["tone"] for t in view["top_themes"]]
    assert tones == ["Mostly positive", "Mixed", "Mostly negative"]
    assert [t["share"] for t in view["top_themes"]] == [42, 24, 12]
    assert view["all_themes"][0]["change"] == "+3.2 pts"
    assert view["all_themes"][0]["change_dir"] == "up"
    assert view["all_themes"][2]["change"] is None  # no previous week
    assert [t["top"] for t in view["all_themes"]] == [True, True, True, False, False]
    assert view["quotes"][0]["theme"] == "Investing Experience & UI"
    assert view["actions"][0] == {
        "n": 1,
        "team": "Product",
        "text": "Redesign onboarding for new users.",
        "theme": "Investing Experience & UI",
        "anchor": "theme-1",
    }
    assert view["actions"][1]["team"] == "General"
    assert view["actions"][1]["anchor"] is None


def test_view_never_contains_the_recipient_address(cfg):
    make_week(cfg)
    view = build_view(cfg, WEEK)
    assert view["recipient_configured"] is True
    assert RECIPIENT not in json.dumps(view, default=str)


def test_view_for_week_without_pulse(cfg):
    make_week(cfg, with_pulse=False)
    view = build_view(cfg, WEEK)
    assert view["has_pulse"] is False
    assert view["week"] == WEEK


def test_load_week_rejects_bad_ids_and_creates_nothing(cfg):
    with pytest.raises(ValueError):
        load_week(cfg, "2026-W99")
    assert load_week(cfg, "2026-W40") is None
    assert not (cfg.resolve(cfg.settings.paths.runs_dir) / "2026-W40").exists()


# ---- publish buttons --------------------------------------------------------------------------

def test_buttons_publish_one_step_each_and_never_repeat(cfg, fake_mcp):
    make_week(cfg)
    with pytest.raises(DashboardError, match="Save to Google Doc first"):
        run_publish_step(cfg, WEEK, "draft")
    assert fake_mcp() == []

    doc = run_publish_step(cfg, WEEK, "doc")
    assert doc.doc_status == "done" and doc.email_status == "pending"
    assert fake_mcp() == ["append_to_google_doc"]

    draft = run_publish_step(cfg, WEEK, "draft")
    assert draft.email_status == "done" and draft.draft_id
    assert fake_mcp()[-1] == "create_gmail_draft"

    run_publish_step(cfg, WEEK, "doc")
    run_publish_step(cfg, WEEK, "draft")
    assert fake_mcp() == ["append_to_google_doc", "create_gmail_draft"]

    saved = load_week(cfg, WEEK).publish
    assert saved is not None and saved.doc_status == "done" and saved.email_status == "done"


def test_failed_validation_blocks_publishing(cfg, fake_mcp):
    make_week(cfg, passed=False)
    with pytest.raises(DashboardError, match="Fix validation issues"):
        run_publish_step(cfg, WEEK, "doc")
    assert fake_mcp() == []


def test_draft_button_refuses_when_email_mode_is_send(cfg, fake_mcp):
    """In send mode the email step would send. The dashboard must never send."""
    make_week(cfg)
    run_publish_step(cfg, WEEK, "doc")
    cfg.settings.publish.email_mode = "send"
    with pytest.raises(DashboardError, match="only creates drafts"):
        run_publish_step(cfg, WEEK, "draft")
    assert "send_gmail" not in fake_mcp()


def test_view_reflects_publish_state(cfg):
    make_week(cfg)
    assert build_view(cfg, WEEK)["draft"]["state"] == "locked"
    run_publish_step(cfg, WEEK, "doc")
    view = build_view(cfg, WEEK)
    assert view["doc"]["state"] == "done" and view["doc"]["url"] == DOC_URL
    assert view["draft"]["state"] == "ready"


# ---- HTTP server ------------------------------------------------------------------------------

@pytest.fixture
def server(cfg, fake_mcp):
    make_week(cfg)
    srv = DashboardServer(("127.0.0.1", 0), cfg)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def _request(srv, method, path, headers=None):
    port = srv.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    base = {"Host": f"127.0.0.1:{port}"}
    conn.request(method, path, headers={**base, **(headers or {})})
    resp = conn.getresponse()
    body = resp.read().decode("utf-8")
    conn.close()
    return resp.status, dict(resp.getheaders()), body


def test_page_renders_real_week_without_email(server):
    status, headers, body = _request(server, "GET", f"/weeks/{WEEK}")
    assert status == 200
    assert headers["Content-Type"].startswith("text/html")
    assert "Investing Experience &amp; UI" in body or "Investing Experience & UI" in body
    assert "Oct 12 – Dec 20" in body
    assert RECIPIENT not in body
    assert "&lt;i&gt;stocks&lt;/i&gt;" in body  # quotes are escaped, never rendered as markup


def test_root_redirects_to_latest_week(server):
    status, headers, _ = _request(server, "GET", "/")
    assert status == 303
    assert headers["Location"] == f"/weeks/{WEEK}"


def test_unknown_or_invalid_week_is_404(server):
    assert _request(server, "GET", "/weeks/2026-W99")[0] == 404
    assert _request(server, "GET", "/weeks/not-a-week")[0] == 404


def test_rejects_foreign_host_header(server):
    status, _, _ = _request(server, "GET", f"/weeks/{WEEK}", headers={"Host": "evil.example.com"})
    assert status == 403


def test_post_requires_custom_header(server, fake_mcp):
    status, _, _ = _request(server, "POST", f"/api/weeks/{WEEK}/doc")
    assert status == 403
    assert fake_mcp() == []


def test_post_refused_for_foreign_host(server, fake_mcp):
    status, _, _ = _request(server, "POST", f"/api/weeks/{WEEK}/doc",
                            headers={"Host": "evil.example.com", "X-Pulse-Request": "1"})
    assert status == 403
    assert fake_mcp() == []


def _post(srv, step: str):
    return _request(srv, "POST", f"/api/weeks/{WEEK}/{step}", headers={"X-Pulse-Request": "1"})


def test_post_publishes_the_doc_then_draft(server, fake_mcp):
    status, _, body = _post(server, "doc")
    assert status == 200 and json.loads(body)["ok"] is True

    status, _, body = _post(server, "draft")
    assert status == 200 and json.loads(body)["ok"] is True
    assert fake_mcp() == ["append_to_google_doc", "create_gmail_draft"]


def test_post_draft_before_doc_returns_conflict(server):
    status, _, body = _post(server, "draft")
    assert status == 409
    assert "Save to Google Doc first" in json.loads(body)["message"]


def test_serve_only_binds_to_localhost(cfg):
    from pulse.dashboard.server import serve

    with pytest.raises(ValueError, match="localhost"):
        serve(cfg, host="0.0.0.0", port=0)


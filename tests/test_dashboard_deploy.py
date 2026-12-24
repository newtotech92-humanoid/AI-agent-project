"""Phase 7.6: the dashboard as a Vercel function (WSGI entry, Redis publish state, snapshots)."""

import base64
import io
import json
import subprocess
import sys

import pytest
from test_dashboard import DOC_URL, RECIPIENT, WEEK, make_week
from test_dashboard import cfg as cfg  # noqa: F401  (fixture)
from test_dashboard import fake_mcp as fake_mcp  # noqa: F401  (fixture)

from pulse.dashboard import state as state_mod
from pulse.dashboard.export import ExportError, export_week
from pulse.dashboard.service import DashboardError, build_view, load_week, run_publish_step
from pulse.dashboard.state import FileState, RedisState, StateBusy, state_for
from pulse.dashboard.wsgi import DeploymentConfigError, allowed_hosts, basic_auth, create_app
from pulse.models import PublishRecord, ValidationReport

HOST = "groww-pulse.vercel.app"


class FakeRedis:
    """Just enough of Redis for the dashboard: GET, SET [NX EX], and the lock-release EVAL."""

    def __init__(self):
        self.data: dict[str, str] = {}
        self.commands: list[tuple] = []

    def __call__(self, *args):
        args = tuple(str(a) for a in args)
        self.commands.append(args)
        cmd = args[0]
        if cmd == "GET":
            return self.data.get(args[1])
        if cmd == "SET":
            key, value, *opts = args[1:]
            if "NX" in opts and key in self.data:
                return None
            self.data[key] = value
            return "OK"
        if cmd == "EVAL":
            key, token = args[3], args[4]
            if self.data.get(key) == token:
                del self.data[key]
                return 1
            return 0
        raise AssertionError(f"unexpected command {cmd}")


@pytest.fixture
def redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setenv("KV_REST_API_URL", "https://fake-upstash.example.com")
    monkeypatch.setenv("KV_REST_API_TOKEN", "test-token")
    monkeypatch.setattr(RedisState, "_cmd", lambda self, *a: fake(*a))
    return fake


def _seed_publish(cfg, **fields):  # noqa: F811
    runs = cfg.resolve(cfg.settings.paths.runs_dir)
    record = PublishRecord(week=WEEK, **fields)
    (runs / WEEK / "publish.json").write_text(record.model_dump_json(), encoding="utf-8")


# ---- bundle size ------------------------------------------------------------------------------

def test_dashboard_imports_no_ml_packages():
    code = ("import sys, pulse.dashboard.wsgi, pulse.dashboard.export; "
            "print([m for m in ('sklearn','numpy','pandas','torch','sentence_transformers') "
            "if m in sys.modules])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


# ---- publish state ----------------------------------------------------------------------------

def test_state_is_files_without_redis_credentials(tmp_path, monkeypatch):
    for name in ("KV_REST_API_URL", "KV_REST_API_TOKEN", "UPSTASH_REDIS_REST_URL",
                 "UPSTASH_REDIS_REST_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    assert isinstance(state_for(tmp_path), FileState)


def test_state_accepts_upstash_variable_names(tmp_path, monkeypatch):
    monkeypatch.delenv("KV_REST_API_URL", raising=False)
    monkeypatch.delenv("KV_REST_API_TOKEN", raising=False)
    monkeypatch.setenv("UPSTASH_REDIS_REST_URL", "https://u.example.com")
    monkeypatch.setenv("UPSTASH_REDIS_REST_TOKEN", "t")
    assert isinstance(state_for(tmp_path), RedisState)


def test_redis_falls_back_to_bundled_publish_json_then_uses_redis(cfg, redis):  # noqa: F811
    make_week(cfg)
    _seed_publish(cfg, doc_status="done", doc_url=DOC_URL, email_status="done", status="Published")
    view = build_view(cfg, WEEK)
    assert view["doc"]["state"] == "done" and view["draft"]["state"] == "done"

    redis.data[f"pulse:publish:{WEEK}"] = PublishRecord(week=WEEK).model_dump_json()
    assert build_view(cfg, WEEK)["doc"]["state"] == "ready"


def test_publish_with_redis_writes_state_to_redis_not_files(cfg, fake_mcp, redis):  # noqa: F811
    make_week(cfg)
    runs = cfg.resolve(cfg.settings.paths.runs_dir)
    run_publish_step(cfg, WEEK, "doc")
    run_publish_step(cfg, WEEK, "draft")
    run_publish_step(cfg, WEEK, "doc")

    assert fake_mcp() == ["append_to_google_doc", "create_gmail_draft"]
    assert not (runs / WEEK / "publish.json").exists()
    saved = PublishRecord.model_validate_json(redis.data[f"pulse:publish:{WEEK}"])
    assert saved.doc_status == "done" and saved.email_status == "done"
    assert RECIPIENT not in redis.data[f"pulse:publish:{WEEK}"]
    assert not [k for k in redis.data if k.startswith("pulse:lock:")]  # lock released


def test_busy_lock_refuses_without_calling_mcp(cfg, fake_mcp, redis):  # noqa: F811
    make_week(cfg)
    redis.data[f"pulse:lock:{WEEK}"] = "someone-else"
    with pytest.raises(DashboardError, match="Another publish is in progress"):
        run_publish_step(cfg, WEEK, "doc")
    assert fake_mcp() == []
    assert redis.data[f"pulse:lock:{WEEK}"] == "someone-else"  # not ours to release


def test_lock_released_when_publish_fails(cfg, fake_mcp, redis, monkeypatch):  # noqa: F811
    make_week(cfg)

    async def boom(*args, **kwargs):
        raise RuntimeError("network down")

    monkeypatch.setattr("pulse.dashboard.service.publish_doc", boom)
    with pytest.raises(RuntimeError):
        run_publish_step(cfg, WEEK, "doc")
    assert f"pulse:lock:{WEEK}" not in redis.data


def test_file_lock_raises_busy_when_held(tmp_path, monkeypatch):
    monkeypatch.setattr(state_mod, "LOCK_SECONDS", 0.01)
    st = FileState(tmp_path)
    with st.lock(WEEK), pytest.raises(StateBusy), st.lock(WEEK):
        pass


def test_redis_rest_request_shape(monkeypatch):
    sent = {}

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(req, timeout):
        sent.update(url=req.full_url, body=json.loads(req.data), auth=req.headers["Authorization"])
        return Resp(b'{"result": "OK"}')

    monkeypatch.setattr(state_mod.urllib.request, "urlopen", fake_urlopen)
    assert RedisState("https://r.example.com/", "tok")._cmd("SET", "k", "v", "EX", 120) == "OK"
    assert sent == {"url": "https://r.example.com", "body": ["SET", "k", "v", "EX", "120"],
                    "auth": "Bearer tok"}


def test_redis_errors_are_raised(monkeypatch):
    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(state_mod.urllib.request, "urlopen",
                        lambda req, timeout: Resp(b'{"error": "WRONGPASS"}'))
    with pytest.raises(state_mod.StateError, match="WRONGPASS"):
        RedisState("https://r.example.com", "bad")._cmd("GET", "k")


# ---- snapshot folder --------------------------------------------------------------------------

def test_runs_dir_override_reads_snapshot(cfg, monkeypatch, tmp_path):  # noqa: F811
    make_week(cfg)
    snapshot = tmp_path / "snapshot"
    export_week(cfg, WEEK, snapshot)
    monkeypatch.setenv("PULSE_RUNS_DIR", str(snapshot))
    monkeypatch.setattr(cfg.settings.paths, "runs_dir", tmp_path / "nowhere")
    assert load_week(cfg, WEEK) is not None


def test_export_copies_page_files_and_strips_errors(cfg, tmp_path):  # noqa: F811
    make_week(cfg)
    _seed_publish(cfg, doc_status="failed", errors=["doc: server said something"], notes=["n"])
    out = tmp_path / "out"
    written = export_week(cfg, WEEK, out)
    names = sorted(p.name for p in written)
    assert names == ["publish.json", "pulse.json", "pulse.md", "ranking.json", "validation.json"]
    exported = PublishRecord.model_validate_json((out / WEEK / "publish.json").read_text("utf-8"))
    assert exported.errors == [] and exported.notes == []
    assert exported.email_to is None


def test_export_refuses_failed_validation(cfg, tmp_path):  # noqa: F811
    make_week(cfg, passed=False)
    with pytest.raises(ExportError, match="failed validation"):
        export_week(cfg, WEEK, tmp_path / "out")


def test_export_refuses_incomplete_week(cfg, tmp_path):  # noqa: F811
    make_week(cfg, with_pulse=False)
    with pytest.raises(ExportError, match="missing"):
        export_week(cfg, WEEK, tmp_path / "out")
    report = ValidationReport.model_validate_json(
        (cfg.resolve(cfg.settings.paths.runs_dir) / WEEK / "validation.json").read_text("utf-8"))
    assert report.passed


# ---- WSGI entrypoint --------------------------------------------------------------------------

def _call(app, method, path, host=HOST, headers=None):
    environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "HTTP_HOST": host}
    for k, v in (headers or {}).items():
        environ["HTTP_" + k.upper().replace("-", "_")] = v
    captured = {}

    def start_response(status, hdrs):
        captured["status"], captured["headers"] = status, dict(hdrs)

    body = b"".join(app(environ, start_response)).decode("utf-8")
    return int(captured["status"].split()[0]), captured["headers"], body


def _auth(user, password):
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}


def test_allowed_hosts_include_vercel_urls():
    env = {"DASHBOARD_ALLOWED_HOSTS": " Pulse.Example.com ,", "VERCEL_URL": "abc-123.vercel.app",
           "VERCEL_PROJECT_PRODUCTION_URL": HOST}
    assert allowed_hosts(env) == {"pulse.example.com", "abc-123.vercel.app", HOST}


def test_basic_auth_needs_both_values():
    assert basic_auth({}) is None
    assert basic_auth({"DASHBOARD_USER": "a", "DASHBOARD_PASSWORD": "b"}) == ("a", "b")
    with pytest.raises(DeploymentConfigError):
        basic_auth({"DASHBOARD_USER": "a"})


def test_wsgi_renders_week_and_rejects_other_hosts(cfg):  # noqa: F811
    make_week(cfg)
    app = create_app(cfg, {"VERCEL_URL": HOST})
    status, headers, _ = _call(app, "GET", "/")
    assert status == 303 and headers["Location"] == f"/weeks/{WEEK}"

    status, headers, body = _call(app, "GET", f"/weeks/{WEEK}")
    assert status == 200 and headers["Content-Type"].startswith("text/html")
    assert headers["X-Frame-Options"] == "DENY" and headers["Cache-Control"] == "no-store"
    assert "Oct 12 – Dec 20" in body and RECIPIENT not in body

    assert _call(app, "GET", f"/weeks/{WEEK}", host="evil.example.com")[0] == 403
    assert _call(app, "GET", f"/weeks/{WEEK}", host="127.0.0.1:8765")[0] == 403


def test_wsgi_without_any_allowed_host_refuses_everything(cfg):  # noqa: F811
    make_week(cfg)
    app = create_app(cfg, {})
    assert _call(app, "GET", f"/weeks/{WEEK}")[0] == 403


def test_wsgi_basic_auth(cfg):  # noqa: F811
    make_week(cfg)
    app = create_app(cfg, {"VERCEL_URL": HOST, "DASHBOARD_USER": "kalpana",
                           "DASHBOARD_PASSWORD": "s3cret:with-colon"})
    status, headers, _ = _call(app, "GET", f"/weeks/{WEEK}")
    assert status == 401 and headers["WWW-Authenticate"].startswith("Basic")
    assert _call(app, "GET", f"/weeks/{WEEK}", headers=_auth("kalpana", "wrong"))[0] == 401
    assert _call(app, "GET", f"/weeks/{WEEK}", headers={"Authorization": "Basic !!!"})[0] == 401
    ok = _call(app, "GET", f"/weeks/{WEEK}", headers=_auth("kalpana", "s3cret:with-colon"))
    assert ok[0] == 200


def test_wsgi_post_requires_custom_header_and_publishes(cfg, fake_mcp, redis):  # noqa: F811
    make_week(cfg)
    app = create_app(cfg, {"VERCEL_URL": HOST, "MCP_API_KEY": "test-key"})
    assert _call(app, "POST", f"/api/weeks/{WEEK}/doc")[0] == 403
    assert fake_mcp() == []

    status, _, body = _call(app, "POST", f"/api/weeks/{WEEK}/doc", headers={"X-Pulse-Request": "1"})
    assert status == 200 and json.loads(body)["ok"] is True
    status, _, body = _call(app, "POST", f"/api/weeks/{WEEK}/draft",
                            headers={"X-Pulse-Request": "1"})
    assert status == 200
    assert fake_mcp() == ["append_to_google_doc", "create_gmail_draft"]


def test_wsgi_read_only_when_no_mcp_key(cfg, fake_mcp, redis):  # noqa: F811
    make_week(cfg)
    app = create_app(cfg, {"VERCEL_URL": HOST})
    status, _, _ = _call(app, "POST", f"/api/weeks/{WEEK}/doc", headers={"X-Pulse-Request": "1"})
    assert status == 403
    assert fake_mcp() == []
    status, _, html = _call(app, "GET", f"/weeks/{WEEK}")
    assert status == 200
    assert "Read-only deployment. Publish locally." in html


def test_wsgi_handles_vercel_rewrite_path(cfg):  # noqa: F811
    make_week(cfg)
    app = create_app(cfg, {"VERCEL_URL": HOST})
    captured: dict = {}

    def start(status, headers):
        captured["status"] = int(status.split()[0])
        captured["headers"] = dict(headers)

    app(
        {"REQUEST_METHOD": "GET", "PATH_INFO": "/api/index", "QUERY_STRING": "__path=/",
         "HTTP_HOST": HOST},
        start,
    )
    assert captured["status"] == 303
    assert captured["headers"]["Location"] == f"/weeks/{WEEK}"

    body = b"".join(app(
        {"REQUEST_METHOD": "GET", "PATH_INFO": "/api/index",
         "QUERY_STRING": f"__path=/weeks/{WEEK}", "HTTP_HOST": HOST},
        start,
    )).decode("utf-8")
    assert captured["status"] == 200
    assert WEEK in body


def test_wsgi_hides_internal_errors(cfg, monkeypatch):  # noqa: F811
    make_week(cfg)
    app = create_app(cfg, {"VERCEL_URL": HOST})

    def broken(*a, **k):
        raise RuntimeError("redis password is hunter2")

    monkeypatch.setattr("pulse.dashboard.app.build_view", broken)
    status, _, body = _call(app, "GET", f"/weeks/{WEEK}")
    assert status == 500 and "hunter2" not in body


def test_wsgi_rejects_other_methods(cfg):  # noqa: F811
    app = create_app(cfg, {"VERCEL_URL": HOST})
    status, headers, _ = _call(app, "DELETE", f"/weeks/{WEEK}")
    assert status == 405 and headers["Allow"] == "GET, POST"


def test_vercel_entry_module_builds_app(monkeypatch):
    monkeypatch.setenv("VERCEL_URL", HOST)
    code = ("import runpy; ns = runpy.run_path('api/index.py'); "
            "print(callable(ns['app']))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip().endswith("True")

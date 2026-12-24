"""Request handling shared by the local server (server.py) and the Vercel entrypoint (wsgi.py).

Safety rules:
- The Host header must be in the allow-list (blocks DNS rebinding and unknown domains).
- Optional HTTP Basic auth on every request (used on Vercel when Deployment Protection is off).
- Every POST must carry `X-Pulse-Request: 1`. A browser can't add that header cross-site without
  a CORS preflight, and no CORS headers are ever sent, so other websites can't trigger publishing.
- Only the two publish steps are actions. Nothing sends email.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from jinja2 import Environment, FileSystemLoader, select_autoescape

from pulse.config import AppConfig
from pulse.dashboard.service import DashboardError, build_view, list_weeks, run_publish_step
from pulse.logging_setup import get_logger
from pulse.weeks import parse_week

log = get_logger("pulse.dashboard")

TEMPLATE_DIR = Path(__file__).parent / "templates"
WEEK_RE = re.compile(r"/weeks/(\d{4}-W\d{2})")
ACTION_RE = re.compile(r"/api/weeks/(\d{4}-W\d{2})/(doc|draft)")
GENERIC_PUBLISH_ERROR = "Couldn't reach the publishing server. Try again."
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}
JSON_TYPE = "application/json; charset=utf-8"
HTML_TYPE = "text/html; charset=utf-8"


@dataclass
class Response:
    status: int
    body: bytes = b""
    content_type: str | None = None
    headers: dict[str, str] = field(default_factory=dict)

    def all_headers(self) -> list[tuple[str, str]]:
        out = dict(SECURITY_HEADERS)
        if self.content_type:
            out["Content-Type"] = self.content_type
        out.update(self.headers)
        out["Content-Length"] = str(len(self.body))
        return list(out.items())


def _json(status: int, payload: dict, headers: dict[str, str] | None = None) -> Response:
    return Response(status, json.dumps(payload).encode("utf-8"), JSON_TYPE, headers or {})


class DashboardApp:
    def __init__(self, cfg: AppConfig, allowed_hosts: Iterable[str],
                 basic_auth: tuple[str, str] | None = None, read_only: bool = False):
        self.cfg = cfg
        self.allowed_hosts = {h.strip().lower() for h in allowed_hosts if h.strip()}
        self.basic_auth = basic_auth
        self.read_only = read_only
        self.env = Environment(loader=FileSystemLoader(TEMPLATE_DIR),
                               autoescape=select_autoescape(["html"]))

    def handle(self, method: str, target: str, headers: Mapping[str, str]) -> Response:
        h = {k.lower(): v for k, v in headers.items()}
        if h.get("host", "").strip().lower() not in self.allowed_hosts:
            return _json(403, {"ok": False, "message": "Forbidden host."})
        if self.basic_auth and not self._authorized(h.get("authorization", "")):
            return _json(401, {"ok": False, "message": "Sign in required."},
                         {"WWW-Authenticate": 'Basic realm="Pulse dashboard", charset="UTF-8"'})
        path = urlsplit(target).path
        try:
            if method == "GET":
                return self._get(path)
            if method == "POST":
                return self._post(path, h)
        except Exception as e:  # keep details in the log, not the page
            log.error("request failed", extra={"path": path, "error": repr(e)})
            return _json(500, {"ok": False, "message": "Something went wrong. Try again."})
        return _json(405, {"ok": False, "message": "Method not allowed."}, {"Allow": "GET, POST"})

    def _authorized(self, header: str) -> bool:
        scheme, _, encoded = header.partition(" ")
        if scheme.lower() != "basic" or not encoded:
            return False
        try:
            decoded = base64.b64decode(encoded.strip(), validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            return False
        user, sep, password = decoded.partition(":")
        expected_user, expected_password = self.basic_auth  # type: ignore[misc]
        user_ok = hmac.compare_digest(user.encode("utf-8"), expected_user.encode("utf-8"))
        pass_ok = hmac.compare_digest(password.encode("utf-8"), expected_password.encode("utf-8"))
        return bool(sep) and user_ok and pass_ok

    def _html(self, week: str | None) -> Response:
        view = build_view(self.cfg, week, read_only=self.read_only)
        html = self.env.get_template("dashboard.html").render(**view)
        return Response(200, html.encode("utf-8"), HTML_TYPE)

    def _get(self, path: str) -> Response:
        if path == "/":
            weeks = list_weeks(self.cfg)
            if weeks:
                return Response(303, headers={"Location": f"/weeks/{weeks[0]}"})
            return self._html(None)
        match = WEEK_RE.fullmatch(path)
        if match:
            try:
                parse_week(match.group(1))
            except ValueError:
                return _json(404, {"ok": False, "message": "Not found."})
            return self._html(match.group(1))
        return _json(404, {"ok": False, "message": "Not found."})

    def _post(self, path: str, headers: dict[str, str]) -> Response:
        if headers.get("x-pulse-request") != "1":
            return _json(403, {"ok": False, "message": "Missing X-Pulse-Request header."})
        if self.read_only:
            return _json(
                403, {"ok": False, "message": "Publishing is disabled on this deployment."}
            )
        match = ACTION_RE.fullmatch(path)
        if not match:
            return _json(404, {"ok": False, "message": "Not found."})
        week, step = match.group(1), match.group(2)
        try:
            record = run_publish_step(self.cfg, week, step)
        except DashboardError as e:
            return _json(409, {"ok": False, "message": str(e)})
        except Exception as e:  # MCP, network or state failure
            log.error("publish step failed", extra={"week": week, "step": step, "error": repr(e)})
            return _json(502, {"ok": False, "message": GENERIC_PUBLISH_ERROR})

        done = record.doc_status == "done" if step == "doc" else record.email_status == "done"
        if not done:
            return _json(502, {"ok": False, "message": GENERIC_PUBLISH_ERROR})
        return _json(200, {"ok": True, "message": "Done."})

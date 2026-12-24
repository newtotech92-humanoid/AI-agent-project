"""WSGI entrypoint for hosting the dashboard on Vercel (see docs/deployment.md).

Environment:
  DASHBOARD_ALLOWED_HOSTS   comma-separated extra hostnames (e.g. a custom domain). The Vercel
                            deployment URLs (VERCEL_URL, VERCEL_BRANCH_URL,
                            VERCEL_PROJECT_PRODUCTION_URL) are always allowed.
  DASHBOARD_USER / DASHBOARD_PASSWORD
                            when both are set, every request needs HTTP Basic auth.
  PULSE_RUNS_DIR            bundled read-only week snapshots (e.g. deploy_data/runs).
  KV_REST_API_URL / KV_REST_API_TOKEN
                            Upstash Redis for publish records and locks.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Mapping
from http import HTTPStatus
from typing import Any
from urllib.parse import parse_qs

from pulse.config import AppConfig, load_config
from pulse.dashboard.app import DashboardApp

VERCEL_HOST_VARS = ("VERCEL_URL", "VERCEL_BRANCH_URL", "VERCEL_PROJECT_PRODUCTION_URL")


class DeploymentConfigError(RuntimeError):
    pass


def allowed_hosts(env: Mapping[str, str]) -> set[str]:
    hosts = {h.strip().lower() for h in env.get("DASHBOARD_ALLOWED_HOSTS", "").split(",")}
    hosts |= {env[v].strip().lower() for v in VERCEL_HOST_VARS if env.get(v)}
    return {h for h in hosts if h}


def basic_auth(env: Mapping[str, str]) -> tuple[str, str] | None:
    user, password = env.get("DASHBOARD_USER", ""), env.get("DASHBOARD_PASSWORD", "")
    if bool(user) != bool(password):
        raise DeploymentConfigError("set both DASHBOARD_USER and DASHBOARD_PASSWORD, or neither")
    return (user, password) if user else None


def is_read_only(env: Mapping[str, str]) -> bool:
    raw = env.get("DASHBOARD_READ_ONLY", "").strip().lower()
    if raw in ("1", "true", "yes"):
        return True
    if raw in ("0", "false", "no"):
        return False
    # Default to read-only when MCP_API_KEY is not configured (no secrets on Vercel).
    return not bool(env.get("MCP_API_KEY", "").strip())


def _request_path(environ: Mapping[str, Any]) -> str:
    path = environ.get("PATH_INFO") or "/"
    if path in ("/api/index", "/api/index.py"):
        qs = parse_qs(environ.get("QUERY_STRING") or "")
        if "__path" in qs and qs["__path"]:
            return qs["__path"][0] or "/"
        return "/"
    return path


def create_app(cfg: AppConfig | None = None, env: Mapping[str, str] | None = None) -> Callable:
    env = os.environ if env is None else env
    dashboard = DashboardApp(
        cfg or load_config(),
        allowed_hosts(env),
        basic_auth(env),
        read_only=is_read_only(env),
    )

    def app(environ: dict[str, Any], start_response: Callable) -> Iterable[bytes]:
        headers = {k[5:].replace("_", "-"): v for k, v in environ.items() if k.startswith("HTTP_")}
        resp = dashboard.handle(environ.get("REQUEST_METHOD", "GET"),
                                _request_path(environ), headers)
        start_response(f"{resp.status} {HTTPStatus(resp.status).phrase}", resp.all_headers())
        return [resp.body]

    app.dashboard = dashboard  # type: ignore[attr-defined]
    return app

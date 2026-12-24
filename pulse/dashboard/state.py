"""Where the dashboard keeps each week's publish record (doc/draft status), plus a per-week lock.

- FileState (local): runs/<week>/publish.json and an in-process lock.
- RedisState (Vercel): Upstash Redis over its REST API, because serverless functions can't keep
  files between requests and several instances may run at once. Until a week has a Redis record,
  the bundled runs/<week>/publish.json (if any) is used as the starting point, so weeks already
  published locally stay marked as done.
"""

from __future__ import annotations

import json
import os
import threading
import urllib.request
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Protocol

from pulse.models import PublishRecord
from pulse.store.run_store import RunStore

PUBLISH_FILE = "publish.json"
KEY_PREFIX = "pulse:publish:"
LOCK_PREFIX = "pulse:lock:"
LOCK_SECONDS = 120
_RELEASE_SCRIPT = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) "
    "else return 0 end"
)
_file_lock = threading.Lock()


class StateBusy(Exception):
    """Another publish action for the same week is running."""


class StateError(Exception):
    """The state backend could not be reached or returned an error."""


class PublishState(Protocol):
    def load(self, week: str) -> PublishRecord | None: ...
    def save(self, record: PublishRecord) -> None: ...
    def lock(self, week: str) -> Any: ...


def _read_file(runs_dir: Path, week: str) -> PublishRecord | None:
    path = runs_dir / week / PUBLISH_FILE
    if not path.is_file():
        return None
    record = PublishRecord.model_validate_json(path.read_text(encoding="utf-8"))
    return record if record.week == week else None


class FileState:
    def __init__(self, runs_dir: Path):
        self.runs_dir = runs_dir

    def load(self, week: str) -> PublishRecord | None:
        return _read_file(self.runs_dir, week)

    def save(self, record: PublishRecord) -> None:
        RunStore(self.runs_dir, record.week).save(PUBLISH_FILE, record)

    @contextmanager
    def lock(self, week: str) -> Iterator[None]:
        if not _file_lock.acquire(timeout=LOCK_SECONDS):
            raise StateBusy(week)
        try:
            yield
        finally:
            _file_lock.release()


class RedisState:
    def __init__(self, url: str, token: str, seed_dir: Path | None = None, timeout: float = 10):
        self.url = url.rstrip("/")
        self.token = token
        self.seed_dir = seed_dir
        self.timeout = timeout

    def _cmd(self, *args: Any) -> Any:
        req = urllib.request.Request(
            self.url,
            data=json.dumps([str(a) for a in args]).encode("utf-8"),
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            raise StateError(f"Redis request failed: {type(e).__name__}") from e
        if "error" in payload:
            raise StateError(f"Redis error: {payload['error']}")
        return payload.get("result")

    def load(self, week: str) -> PublishRecord | None:
        raw = self._cmd("GET", KEY_PREFIX + week)
        if raw:
            record = PublishRecord.model_validate_json(raw)
            return record if record.week == week else None
        return _read_file(self.seed_dir, week) if self.seed_dir else None

    def save(self, record: PublishRecord) -> None:
        self._cmd("SET", KEY_PREFIX + record.week, record.model_dump_json())

    @contextmanager
    def lock(self, week: str) -> Iterator[None]:
        key, token = LOCK_PREFIX + week, uuid.uuid4().hex
        if self._cmd("SET", key, token, "NX", "EX", LOCK_SECONDS) != "OK":
            raise StateBusy(week)
        try:
            yield
        finally:
            self._cmd("EVAL", _RELEASE_SCRIPT, 1, key, token)


def redis_credentials() -> tuple[str, str] | None:
    """Upstash REST credentials from either the Vercel KV or the Upstash variable names."""
    for url_env, token_env in (("KV_REST_API_URL", "KV_REST_API_TOKEN"),
                               ("UPSTASH_REDIS_REST_URL", "UPSTASH_REDIS_REST_TOKEN")):
        url, token = os.getenv(url_env), os.getenv(token_env)
        if url and token:
            return url, token
    return None


def state_for(runs_dir: Path) -> PublishState:
    creds = redis_credentials()
    if creds:
        return RedisState(*creds, seed_dir=runs_dir)
    return FileState(runs_dir)

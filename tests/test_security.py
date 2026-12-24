"""Phase 8 security review, enforced: secrets and raw data stay out of git and deployments."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)


@pytest.fixture(scope="module")
def git_repo() -> None:
    if shutil.which("git") is None or _git("rev-parse", "--git-dir").returncode != 0:
        pytest.skip("not a git checkout")


@pytest.mark.parametrize("path", [
    ".env",
    "data/raw/play/com.nextbillion.groww_public_20261220.csv",
    "data/raw/other/export.csv",
    "runs/2026-W51/reviews.clean.jsonl",
    "runs/.cache/llm/abc.json",
    ".vercel/project.json",
])
def test_sensitive_paths_are_git_ignored(git_repo, path):
    assert _git("check-ignore", "-q", path).returncode == 0, f"{path} is not git-ignored"


def test_no_secrets_or_raw_data_tracked(git_repo):
    tracked = _git("ls-files").stdout.splitlines()
    assert ".env" not in tracked
    assert not [p for p in tracked if p.startswith("data/raw/") and not p.endswith(".gitkeep")]
    assert not [p for p in tracked if p.startswith("runs/") and not p.endswith(".gitkeep")]


def test_env_example_has_no_values():
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            assert value in ("", "you@example.com", "INFO"), f"{key} has a real-looking value"


def test_vercel_upload_excludes_secrets_and_raw_data():
    ignored = (ROOT / ".vercelignore").read_text(encoding="utf-8").splitlines()
    for entry in (".env", "/data/", "/runs/"):
        assert entry in ignored


def test_mcp_config_reads_key_from_environment():
    text = (ROOT / "config" / "mcp.json").read_text(encoding="utf-8")
    assert "${MCP_API_KEY}" in text
    assert not re.search(r"Bearer (?!\$\{)", text), "hard-coded bearer token in mcp.json"


@pytest.mark.parametrize("workflow", sorted(WORKFLOWS.glob("*.yml")), ids=lambda p: p.name)
def test_workflows_use_least_privilege_and_secret_refs(workflow):
    text = workflow.read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    assert "permissions" in data, f"{workflow.name} must declare top-level permissions"
    for key in ("GROQ_API_KEY", "MCP_API_KEY", "PULSE_RECIPIENT", "PULSE_DOC_ID"):
        for m in re.finditer(rf"{key}\s*:\s*(.+)", text):
            assert m.group(1).strip().startswith("${{ secrets."), f"{key} must come from secrets"
    assert not re.search(r"echo .*secrets\.", text), "workflow echoes a secret"

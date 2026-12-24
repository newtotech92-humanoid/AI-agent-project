"""End-to-end dry run through the CLI on the 500-review synthetic fixture (runs in CI)."""

import json
import re
import shutil
from pathlib import Path

from typer.testing import CliRunner

import pulse.__main__ as cli
from pulse.__main__ import app

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic_reviews.csv"
WEEK = "2026-W51"
PLANTED_PII = [r"@example\.com", r"\+91 ?98\d{8}", r"ABCDE\d{4}F", r"@okaxis", r"Anil Kumar"]


def test_full_dry_run_on_synthetic_fixture(monkeypatch, tmp_cfg, fake_llm):
    monkeypatch.setattr(cli, "load_config", lambda: tmp_cfg)
    play = tmp_cfg.root / "data" / "raw" / "play"
    play.mkdir(parents=True)
    shutil.copy(FIXTURE, play / "com.nextbillion.groww_public_20261220.csv")

    result = CliRunner().invoke(app, ["run", "--week", WEEK, "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "total" in result.output and "tokens" in result.output

    run_dir = tmp_cfg.root / "runs" / WEEK
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "ok"
    stages = manifest["stages"]
    assert all(stages[s]["status"] == "ok" for s in list(stages)[:-1])
    assert stages["publish"]["status"] == "skipped"

    summary = manifest["summary"]
    assert summary["reviews_raw"] > 400
    assert 0 < summary["reviews_clean"] <= summary["reviews_raw"]
    assert 1 <= summary["themes"] <= 5
    assert summary["words"] <= 250
    assert summary["llm_calls"] == len(fake_llm.requests) == 1
    assert summary["llm_cost_usd"] > 0
    assert manifest["versions"]["prompt.actions"] == "actions.v2"

    validation = json.loads((run_dir / "validation.json").read_text(encoding="utf-8"))
    assert validation["passed"] is True

    pulse = json.loads((run_dir / "pulse.json").read_text(encoding="utf-8"))
    assert len(pulse["top_themes"]) == 3
    assert len(pulse["quotes"]) == 3
    assert len(pulse["actions"]) == 3
    assert pulse["word_count"] <= 250

    markdown = (run_dir / "pulse.md").read_text(encoding="utf-8")
    for pattern in PLANTED_PII:
        assert not re.search(pattern, markdown), pattern
    assert not (run_dir / "publish.json").exists()

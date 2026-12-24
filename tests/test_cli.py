import json
import shutil
from datetime import date
from pathlib import Path

import pytest
from typer.testing import CliRunner

import pulse.__main__ as cli
from pulse.__main__ import app
from pulse.weeks import current_week, parse_week, previous_week, review_window, week_range

runner = CliRunner()


FIXTURE = Path(__file__).parent / "fixtures" / "synthetic_reviews.csv"


@pytest.fixture
def isolated(monkeypatch, tmp_cfg):
    monkeypatch.setattr(cli, "load_config", lambda: tmp_cfg)
    return tmp_cfg


@pytest.fixture
def with_reviews(isolated):
    play = isolated.root / "data" / "raw" / "play"
    play.mkdir(parents=True)
    shutil.copy(FIXTURE, play / "com.nextbillion.groww_public_20261220.csv")
    return isolated


def test_help():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "run" in result.output


def test_check_config():
    result = runner.invoke(app, ["check-config"])
    assert result.exit_code == 0, result.output
    assert "Configuration OK" in result.output


def test_run_dry_run_writes_manifest(with_reviews):
    result = runner.invoke(app, ["run", "--week", "2026-W51", "--dry-run"])
    assert result.exit_code == 0, result.output

    manifest = json.loads((with_reviews.root / "runs" / "2026-W51" / "manifest.json").read_text())
    assert manifest["status"] == "ok"
    assert manifest["dry_run"] is True
    assert list(manifest["stages"]) == list(cli.STAGE_NAMES)
    assert all(s["status"] in ("ok", "skipped") for s in manifest["stages"].values())
    assert manifest["stages"]["ingest"]["status"] == "ok"
    assert manifest["stages"]["publish"]["note"] == "dry run"


def test_run_without_reviews_fails_clearly(isolated):
    result = runner.invoke(app, ["run", "--week", "2026-W51", "--dry-run"])
    assert result.exit_code == 1
    assert "pulse fetch" in result.output


def test_run_resume_without_artifacts_fails(isolated):
    result = runner.invoke(app, ["run", "--week", "2026-W51", "--from-stage", "compose"])
    assert result.exit_code == 1
    assert "cannot resume" in result.output


@pytest.mark.parametrize("week", ["2026-51", "2026-W54", "abc"])
def test_run_rejects_bad_week(week):
    result = runner.invoke(app, ["run", "--week", week])
    assert result.exit_code != 0


def test_run_rejects_unknown_stage():
    result = runner.invoke(app, ["run", "--from-stage", "nope"])
    assert result.exit_code != 0


def test_week_helpers():
    assert parse_week("2026-W51") == (2026, 51)
    assert week_range("2026-W51") == (date(2026, 12, 14), date(2026, 12, 20))
    assert current_week(date(2026, 12, 20)) == "2026-W51"
    assert current_week(date(2027, 1, 1)) == "2026-W53"
    assert review_window("2026-W51", 10) == (date(2026, 10, 12), date(2026, 12, 20))
    assert previous_week(date(2026, 12, 21)) == "2026-W51"  # Monday run reports last week
    assert previous_week(date(2027, 1, 4)) == "2026-W53"


def test_week_command_prints_iso_week(isolated):
    result = runner.invoke(app, ["week", "--previous"])
    assert result.exit_code == 0
    parse_week(result.output.strip())

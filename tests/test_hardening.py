"""Phase 8 error handling and observability: clear failures, warnings, and run summaries."""

import csv
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

import pulse.__main__ as cli
from pulse.__main__ import app
from pulse.ingest.stage import NoReviewsError, ingest
from pulse.orchestrator import Orchestrator, RunContext, StageFailed, StageResult, build_pipeline
from pulse.stages import IMPLEMENTED
from pulse.store.run_store import RunStore
from pulse.weeks import week_range

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic_reviews.csv"
WEEK = "2026-W51"
runner = CliRunner()


def _write_reviews(play: Path, n: int, text: str) -> None:
    play.mkdir(parents=True, exist_ok=True)
    with (play / "com.nextbillion.groww_public_20261220.csv").open(
        "w", encoding="utf-8", newline=""
    ) as f:
        writer = csv.writer(f)
        writer.writerow(["review_id", "rating", "text", "review_date", "app_version"])
        for i in range(n):
            writer.writerow([f"r{i}", 1 + i % 5, f"{text} {i}", "2026-12-15T10:00:00Z", "7.2.0"])


def _ctx(cfg) -> RunContext:
    return RunContext(cfg, WEEK, week_range(WEEK), RunStore(cfg.root / "runs", WEEK))


def test_ingest_fails_when_largest_source_is_below_min_reviews(tmp_cfg):
    _write_reviews(tmp_cfg.root / "data" / "raw" / "play", 10,
                   "The app keeps crashing whenever I open the portfolio page")
    with pytest.raises(NoReviewsError, match=r"largest source \(play_public\) has 10.*at least 50"):
        ingest(_ctx(tmp_cfg))


def test_ingest_min_reviews_is_configurable(tmp_cfg):
    _write_reviews(tmp_cfg.root / "data" / "raw" / "play", 10,
                   "The app keeps crashing whenever I open the portfolio page")
    tmp_cfg.settings.window.min_reviews = 5
    assert ingest(_ctx(tmp_cfg)).counts["raw_reviews"] == 10


def test_ingest_notes_empty_sources(tmp_cfg):
    play = tmp_cfg.root / "data" / "raw" / "play"
    play.mkdir(parents=True)
    shutil.copy(FIXTURE, play / "com.nextbillion.groww_public_20261220.csv")
    result = ingest(_ctx(tmp_cfg))
    assert "empty sources: play_console" in result.note


def test_clean_fails_clearly_when_everything_is_filtered(tmp_cfg):
    _write_reviews(tmp_cfg.root / "data" / "raw" / "play", 60, "bad app")
    with pytest.raises(StageFailed, match="all 60 reviews were filtered out") as info:
        build_pipeline(tmp_cfg, IMPLEMENTED).run(WEEK, dry_run=True)
    assert info.value.stage == "clean"


def test_summary_totals_llm_tokens_and_cost(tmp_cfg):
    tmp_cfg.settings.llm.price_input_per_mtok = 1.0
    tmp_cfg.settings.llm.price_output_per_mtok = 2.0
    orch = Orchestrator(tmp_cfg)
    orch.register("a", lambda ctx: StageResult(counts={"llm.calls": 1, "llm.prompt_tokens": 1000,
                                                       "llm.completion_tokens": 500}))
    orch.register("b", lambda ctx: StageResult(counts={"llm.calls": 2, "llm.prompt_tokens": 3000,
                                                       "llm.completion_tokens": 1500},
                                               versions={"prompt.x": "x.v1"}))
    m = orch.run(WEEK)

    assert m.summary["llm_calls"] == 3
    assert m.summary["llm_prompt_tokens"] == 4000
    assert m.summary["llm_completion_tokens"] == 2000
    assert m.summary["llm_cost_usd"] == pytest.approx((4000 * 1.0 + 2000 * 2.0) / 1e6)
    assert m.summary["llm_model"] == tmp_cfg.settings.llm.model
    assert m.versions["prompt.x"] == "x.v1"
    saved = RunStore(tmp_cfg.root / "runs", WEEK).load_manifest()
    assert saved.summary == m.summary


def test_summary_is_saved_on_failure(tmp_cfg):
    def boom(ctx):
        raise RuntimeError("nope")

    orch = Orchestrator(tmp_cfg)
    orch.register("ok", lambda ctx: StageResult(counts={"llm.calls": 1}))
    orch.register("boom", boom)
    with pytest.raises(StageFailed):
        orch.run(WEEK)
    saved = RunStore(tmp_cfg.root / "runs", WEEK).load_manifest()
    assert saved.status == "failed"
    assert saved.summary["llm_calls"] == 1


def test_cli_prints_resume_hint_after_llm_failure(monkeypatch, tmp_cfg, fake_llm):
    monkeypatch.setattr(cli, "load_config", lambda: tmp_cfg)
    play = tmp_cfg.root / "data" / "raw" / "play"
    play.mkdir(parents=True)
    shutil.copy(FIXTURE, play / "com.nextbillion.groww_public_20261220.csv")
    fake_llm.replies = ["not json"]

    result = runner.invoke(app, ["run", "--week", WEEK, "--dry-run"])

    assert result.exit_code == 1
    assert "stage 'actions' failed" in result.output
    assert f"--week {WEEK} --from-stage actions --dry-run" in result.output


def test_cli_has_no_resume_hint_for_ingest(monkeypatch, tmp_cfg):
    monkeypatch.setattr(cli, "load_config", lambda: tmp_cfg)
    result = runner.invoke(app, ["run", "--week", WEEK, "--dry-run"])
    assert result.exit_code == 1
    assert "--from-stage" not in result.output

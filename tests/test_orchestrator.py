import pytest

from pulse.models import Theme
from pulse.orchestrator import (
    STAGE_NAMES,
    Orchestrator,
    ResumeError,
    StageFailed,
    StageResult,
    build_pipeline,
    config_hash,
)
from pulse.store.run_store import RunStore

WEEK = "2026-W51"


def _theme() -> Theme:
    return Theme(theme_id="T1", label="Withdrawals", description="Slow payouts")


def test_default_pipeline_dry_run(tmp_cfg):
    m = build_pipeline(tmp_cfg).run(WEEK, dry_run=True)
    assert m.status == "ok"
    assert list(m.stages) == list(STAGE_NAMES)
    assert all(r.status == "skipped" for r in m.stages.values())
    assert m.stages["publish"].note == "dry run"

    saved = (tmp_cfg.root / "runs" / WEEK / "manifest.json").read_text()
    assert '"status": "ok"' in saved


def test_stages_run_in_order_and_share_state(tmp_cfg):
    calls = []

    def first(ctx):
        calls.append("first")
        ctx.state["n"] = 3
        return StageResult(counts={"n": 3})

    def second(ctx):
        calls.append("second")
        assert ctx.state["n"] == 3

    orch = Orchestrator(tmp_cfg)
    orch.register("first", first)
    orch.register("second", second)
    m = orch.run(WEEK)

    assert calls == ["first", "second"]
    assert m.stages["first"].counts == {"n": 3}
    assert m.stages["second"].status == "ok"
    assert m.stages["first"].duration_ms is not None


def test_duplicate_stage_rejected(tmp_cfg):
    orch = Orchestrator(tmp_cfg)
    orch.register("a", lambda ctx: None)
    with pytest.raises(ValueError):
        orch.register("a", lambda ctx: None)


def test_failure_recorded_and_stops(tmp_cfg):
    ran = []

    def boom(ctx):
        raise RuntimeError("bad input")

    orch = Orchestrator(tmp_cfg)
    orch.register("boom", boom)
    orch.register("after", lambda ctx: ran.append(1))

    with pytest.raises(StageFailed, match="boom"):
        orch.run(WEEK)

    manifest = RunStore(tmp_cfg.root / "runs", WEEK).load_manifest()
    assert manifest.status == "failed"
    assert manifest.stages["boom"].status == "failed"
    assert "bad input" in manifest.stages["boom"].error
    assert manifest.stages["after"].status == "pending"
    assert ran == []


def test_ok_stage_must_write_declared_outputs(tmp_cfg):
    orch = Orchestrator(tmp_cfg)
    orch.register("themes", lambda ctx: StageResult(), outputs=("themes.json",))
    with pytest.raises(StageFailed, match="declared outputs"):
        orch.run(WEEK)


def test_resume_reuses_saved_outputs(tmp_cfg):
    calls = []

    def themes(ctx):
        calls.append("themes")
        ctx.store.save("themes.json", [_theme()])

    def compose(ctx):
        calls.append("compose")
        themes_ = ctx.store.load_list("themes.json", Theme)
        ctx.store.save("pulse.md", f"# {themes_[0].label}")

    def make():
        orch = Orchestrator(tmp_cfg)
        orch.register("themes", themes, outputs=("themes.json",))
        orch.register("compose", compose, outputs=("pulse.md",))
        return orch

    make().run(WEEK)
    calls.clear()

    m = make().run(WEEK, from_stage="compose")
    assert calls == ["compose"]
    assert m.from_stage == "compose"
    assert m.stages["themes"].status == "reused"
    assert m.stages["compose"].status == "ok"


def test_resume_fails_when_outputs_missing(tmp_cfg):
    with pytest.raises(ResumeError, match="clean"):
        build_pipeline(tmp_cfg).run(WEEK, from_stage="themes")


def test_unknown_from_stage(tmp_cfg):
    with pytest.raises(ValueError):
        build_pipeline(tmp_cfg).run(WEEK, from_stage="nope")


def test_build_pipeline_rejects_unknown_impl(tmp_cfg):
    with pytest.raises(ValueError):
        build_pipeline(tmp_cfg, {"nope": lambda ctx: None})


def test_publish_runs_when_not_dry_run(tmp_cfg):
    def publish(ctx):
        ctx.store.save("publish.json", [])

    m = build_pipeline(tmp_cfg, {"publish": publish}).run(WEEK)
    assert m.stages["publish"].status == "ok"


def test_config_hash_stable(tmp_cfg):
    assert config_hash(tmp_cfg) == config_hash(tmp_cfg)
    changed = tmp_cfg.model_copy(deep=True)
    changed.settings.window.weeks = 12
    assert config_hash(changed) != config_hash(tmp_cfg)

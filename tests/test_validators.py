import shutil
from datetime import date
from pathlib import Path

import pytest

from pulse.compose.render import ComposeInput, compose
from pulse.models import ActionIdea, Pulse, Quote, Review, Theme, ValidationReport
from pulse.orchestrator import StageFailed, build_pipeline
from pulse.stages import IMPLEMENTED
from pulse.store.run_store import RunStore
from pulse.validate.validators import ValidationContext, run_validators

TEMPLATES = Path(__file__).parent.parent / "templates"
FIXTURE = Path(__file__).parent / "fixtures" / "synthetic_reviews.csv"
WEEK = "2026-W51"

TEXTS = {
    "r1": "Withdrawal has been pending for a week and the money is still not credited.",
    "r2": "The app crashes every morning at market open and my orders fail to go through.",
    "r3": "Customer support closed my ticket without fixing anything, really disappointed.",
}


def _reviews() -> dict[str, Review]:
    return {rid: Review(review_id=rid, rating=1, text_clean=t, review_date=date(2026, 12, 15),
                        week=WEEK) for rid, t in TEXTS.items()}


def _themes(n: int = 5) -> list[Theme]:
    return [Theme(theme_id=f"T{i}", label=f"Theme {i}", description="Short description.",
                  size=10, share=0.2, avg_rating=1.5) for i in range(1, n + 1)]


def _pulse(quotes=None, actions=None, themes=None, **compose_kw) -> Pulse:
    top = themes or _themes()[:3]
    quotes = quotes or [Quote(theme_id=f"T{i}", review_id=f"r{i}", text=TEXTS[f"r{i}"],
                              rating=1) for i in (1, 2, 3)]
    actions = actions or [ActionIdea(text=f"Support: fix issue {i} to cut tickets by 20%.",
                                     theme_ids=[f"T{i}"]) for i in (1, 2, 3)]
    inp = ComposeInput(week=WEEK, period=(date(2026, 12, 14), date(2026, 12, 20)),
                       window=(date(2026, 10, 12), date(2026, 12, 20)), themes=top,
                       quotes=quotes, actions=actions, reviews=100, avg_rating=2.0,
                       themes_total=5, **compose_kw)
    pulse, _ = compose(inp, TEMPLATES, 250)
    return pulse


def _run(pulse: Pulse, themes=None, reviews=None) -> ValidationReport:
    return run_validators(ValidationContext(
        pulse=pulse, all_themes=themes or _themes(), reviews=reviews or _reviews()))


def _failed(report: ValidationReport) -> dict[str, list[str]]:
    return {r.name: r.errors for r in report.results if not r.passed}


def test_valid_pulse_passes_all_validators():
    report = _run(_pulse())
    assert report.passed, _failed(report)
    assert [r.name for r in report.results] == [
        "ThemeCountValidator", "QuoteVerbatimValidator", "ActionValidator",
        "LengthValidator", "PiiValidator",
    ]


def test_fake_quote_is_rejected():
    fake = Quote(theme_id="T1", review_id="r1", text="Withdrawal is instant and great!", rating=1)
    pulse = _pulse(quotes=[fake, *_pulse().quotes[1:]])
    failed = _failed(_run(pulse))
    assert "not an exact substring" in failed["QuoteVerbatimValidator"][0]


def test_edited_quote_in_markdown_is_rejected():
    pulse = _pulse()
    pulse = pulse.model_copy(update={"markdown": pulse.markdown.replace("pending", "stuck")})
    failed = _failed(_run(pulse))
    assert any("verbatim in the rendered pulse" in e for e in failed["QuoteVerbatimValidator"])


def test_planted_pii_is_rejected():
    pulse = _pulse()
    md = pulse.markdown + "\nContact rahul.sharma25@gmail.com or 9876543210.\n"
    pulse = pulse.model_copy(update={"markdown": md})
    failed = _failed(_run(pulse))
    assert "email" in failed["PiiValidator"][0] and "phone" in failed["PiiValidator"][0]


def test_300_word_body_is_rejected():
    pulse = _pulse()
    md = pulse.markdown + "\n" + " ".join(["filler"] * 300) + "\n"
    pulse = pulse.model_copy(update={"markdown": md})
    errors = _failed(_run(pulse))["LengthValidator"]
    assert any("max is 250" in e for e in errors)


def test_too_many_themes_and_wrong_shown_count():
    pulse = _pulse(themes=_themes()[:2], quotes=_pulse().quotes[:2],
                   actions=_pulse().actions[:2])
    too_many = _themes(5) + [Theme(theme_id="T5", label="Extra", description="d")]
    failed = _failed(_run(pulse, themes=too_many))
    errs = failed["ThemeCountValidator"]
    assert any("exceed the limit of 5" in e for e in errs)
    assert any("expected exactly 3" in e for e in errs)
    assert "expected exactly 3" in failed["QuoteVerbatimValidator"][0]
    assert "expected exactly 3" in failed["ActionValidator"][0]


def test_action_with_unknown_theme_is_rejected():
    actions = _pulse().actions
    bad = [actions[0], actions[1], ActionIdea(text="Product: do something.", theme_ids=["T4"])]
    failed = _failed(_run(_pulse(actions=bad)))
    assert "not shown in the pulse" in failed["ActionValidator"][0]


def test_other_theme_cannot_be_shown():
    themes = _themes()[:2] + [Theme(theme_id="T3", label="Other", description="d")]
    failed = _failed(_run(_pulse(themes=themes)))
    assert any("must not be shown" in e for e in failed["ThemeCountValidator"])


def _pipeline_cfg(tmp_cfg):
    play = tmp_cfg.root / "data" / "raw" / "play"
    play.mkdir(parents=True)
    shutil.copy(FIXTURE, play / "com.nextbillion.groww_public_20261220.csv")
    tmp_cfg.settings.themes.backend = "tfidf"
    return tmp_cfg


def test_dry_run_end_to_end_produces_valid_pulse(tmp_cfg):
    cfg = _pipeline_cfg(tmp_cfg)
    manifest = build_pipeline(cfg, IMPLEMENTED).run(WEEK, dry_run=True)
    assert manifest.status == "ok"
    assert manifest.stages["compose"].status == "ok"
    assert manifest.stages["validate"].status == "ok"
    assert manifest.stages["publish"].status == "skipped"

    store = RunStore(cfg.root / "runs", WEEK)
    md = store.load_text("pulse.md")
    report = store.load("validation.json", ValidationReport)
    assert report.passed
    assert md.startswith("# Groww Weekly Review Pulse — Week 2026-W51")
    assert store.load("pulse.json", Pulse).markdown == md


def test_validation_failure_stops_the_run(tmp_cfg, fake_llm):
    cfg = _pipeline_cfg(tmp_cfg)
    build_pipeline(cfg, IMPLEMENTED).run(WEEK, dry_run=True)
    store = RunStore(cfg.root / "runs", WEEK)
    pulse = store.load("pulse.json", Pulse)
    store.save("pulse.json", pulse.model_copy(
        update={"markdown": pulse.markdown + "\nEmail me: someone@example.com\n"}))

    with pytest.raises(StageFailed, match="PiiValidator"):
        build_pipeline(cfg, IMPLEMENTED).run(WEEK, from_stage="validate")
    manifest = store.load_manifest()
    assert manifest.stages["validate"].status == "failed"
    assert manifest.stages["publish"].status == "pending"
    assert not store.load("validation.json", ValidationReport).passed

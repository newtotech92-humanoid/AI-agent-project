from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from pulse.models import ActionIdea, Manifest, Pulse, Quote, RawReview, Review, StageRecord, Theme
from pulse.store.run_store import ArtifactNotFound, RunStore


def _review(i: int = 1) -> Review:
    text = f"Withdrawal took 5 days, support did not respond #{i}"
    return Review(
        review_id=Review.make_id("play", None, text),
        rating=2,
        text_clean=text,
        review_date=date(2026, 12, 15),
        week="2026-W51",
        lang="en",
        app_version="7.1.0",
        pii_redactions=1,
    )


def _theme() -> Theme:
    return Theme(
        theme_id="T1",
        label="Withdrawals & Settlements",
        description="Delays in withdrawing funds to bank",
        review_ids=["a", "b"],
        size=2,
        share=0.4,
        avg_rating=1.5,
        wow_growth=0.1,
        score=0.62,
    )


def _pulse() -> Pulse:
    theme = _theme()
    return Pulse(
        week="2026-W51",
        period=(date(2026, 12, 14), date(2026, 12, 20)),
        stats={"reviews": 120, "avg_rating": 3.4},
        top_themes=[theme],
        quotes=[Quote(theme_id="T1", review_id="a", text="Withdrawal took 5 days", rating=2)],
        actions=[ActionIdea(text="Show withdrawal ETA in app", theme_ids=["T1"])],
        markdown="# Pulse",
        word_count=2,
    )


@pytest.fixture
def store(tmp_path) -> RunStore:
    return RunStore(tmp_path / "runs", "2026-W51")


def test_store_creates_week_dir(store, tmp_path):
    assert store.dir == tmp_path / "runs" / "2026-W51"
    assert store.dir.is_dir()


def test_store_rejects_bad_week(tmp_path):
    with pytest.raises(ValueError):
        RunStore(tmp_path, "2026-51")


def test_jsonl_round_trip(store):
    reviews = [_review(i) for i in range(3)]
    store.save("reviews.clean.jsonl", reviews)
    assert store.load_list("reviews.clean.jsonl", Review) == reviews


def test_json_list_round_trip(store):
    themes = [_theme()]
    store.save("themes.json", themes)
    assert store.load_list("themes.json", Theme) == themes


def test_json_model_round_trip(store):
    pulse = _pulse()
    store.save("pulse.json", pulse)
    assert store.load("pulse.json", Pulse) == pulse


def test_markdown_round_trip(store):
    store.save("pulse.md", "# Groww Weekly Review Pulse\n")
    assert store.load_text("pulse.md") == "# Groww Weekly Review Pulse\n"


def test_unicode_preserved(store):
    r = _review().model_copy(update={"text_clean": "पैसे नहीं आए ₹500 😡"})
    store.save("reviews.clean.jsonl", [r])
    assert store.load_list("reviews.clean.jsonl", Review)[0].text_clean == "पैसे नहीं आए ₹500 😡"


def test_manifest_round_trip(store):
    now = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
    m = Manifest(
        week="2026-W51",
        period=(date(2026, 12, 14), date(2026, 12, 20)),
        created_at=now,
        updated_at=now,
        config_hash="abc",
        stages={"clean": StageRecord(status="ok", counts={"reviews": 10})},
    )
    store.save_manifest(m)
    assert store.load_manifest() == m


def test_missing_artifact(store):
    assert store.load_manifest() is None
    with pytest.raises(ArtifactNotFound):
        store.load_text("pulse.md")


def test_unsupported_extension(store):
    with pytest.raises(ValueError):
        store.save("data.csv", "x")


def test_no_temp_files_left(store):
    store.save("pulse.md", "x")
    assert [p.name for p in store.dir.iterdir()] == ["pulse.md"]


def test_review_validation():
    with pytest.raises(ValidationError):
        Review.model_validate({**_review().model_dump(), "rating": 6})
    with pytest.raises(ValidationError):
        Review.model_validate({**_review().model_dump(), "reviewer_name": "x"})


def test_theme_id_pattern():
    with pytest.raises(ValidationError):
        Theme.model_validate({**_theme().model_dump(), "theme_id": "T6"})


def test_action_requires_theme():
    with pytest.raises(ValidationError):
        ActionIdea(text="Do something", theme_ids=[])


def test_review_id_stable():
    assert Review.make_id("play", "x1", "a") == Review.make_id("play", "x1", "b")
    assert Review.make_id("play", None, "a") != Review.make_id("play", None, "b")


def test_raw_review_accepts_extra_fields_bag():
    r = RawReview(source="play", text="ok", review_date=datetime(2026, 12, 1), extra={"x": 1})
    assert r.extra == {"x": 1}

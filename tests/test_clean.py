import shutil
from datetime import UTC, date, datetime
from pathlib import Path

from pulse.clean.filter import filter_reviews, is_emoji_only, word_count
from pulse.clean.normalize import detect_language, normalize_review, strip_emojis
from pulse.models import RawReview, Review
from pulse.orchestrator import build_pipeline
from pulse.stages import IMPLEMENTED
from pulse.store.run_store import RunStore

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic_reviews.csv"
WEEK = "2026-W51"


def _rev(text: str, d: date = date(2026, 12, 15), rating: int = 2, rid: str = "r1") -> Review:
    return Review(
        review_id=rid,
        rating=rating,
        text_clean=text,
        review_date=d,
        week="2026-W51",
        lang="en",
    )


def test_word_count_and_min_words_at_least_8():
    seven_words = "one two three four five six seven"
    eight_words = "one two three four five six seven eight"
    assert word_count(seven_words) == 7
    assert word_count(eight_words) == 8
    assert is_emoji_only("😡😡🔥🔥!!!")

    reviews = [
        _rev("😡🔥", rid="emoji"),
        _rev(seven_words, rid="w7"),
        _rev(eight_words, rid="w8"),
    ]
    kept, stats = filter_reviews(
        reviews, since=date(2026, 12, 1), until=date(2026, 12, 20), min_words=8
    )
    assert [r.review_id for r in kept] == ["w8"]
    assert stats.empty_or_emoji == 1
    assert stats.too_short == 1


def test_strips_emojis_and_drops_non_english_reviews():
    raw_with_emoji = RawReview(
        source="play",
        external_id="e1",
        rating=1,
        text="This app crashes every morning during market hours 😡🔥",
        review_date=datetime(2026, 12, 15, 10, 0, tzinfo=UTC),
    )
    rev_emoji = normalize_review(raw_with_emoji, use_ner=False, remove_emojis=True)
    assert rev_emoji is not None
    assert rev_emoji.text_clean == "This app crashes every morning during market hours"
    assert strip_emojis("Hello 😊 world 🚀") == "Hello  world "
    assert strip_emojis("⭐⭐⭐⭐⭐ Best app ⏰⬆️") == " Best app "

    hindi = _rev("यह ऐप बहुत खराब है पैसे निकालने में बहुत दिक्कत होती है", rid="hindi").model_copy(
        update={"lang": "hi"}
    )
    kept, stats = filter_reviews(
        [rev_emoji, hindi],
        since=date(2026, 12, 1),
        until=date(2026, 12, 20),
        min_words=8,
        english_only=True,
    )
    assert [r.review_id for r in kept] == [rev_emoji.review_id]
    assert stats.non_english_dropped == 1


def test_window_boundaries_inclusive():
    text = "This review has more than eight words for boundary testing."
    reviews = [
        _rev(text + " a", d=date(2026, 10, 11), rid="before"),
        _rev(text + " b", d=date(2026, 10, 12), rid="start"),
        _rev(text + " c", d=date(2026, 12, 20), rid="end"),
        _rev(text + " d", d=date(2026, 12, 21), rid="after"),
    ]
    kept, stats = filter_reviews(
        reviews, since=date(2026, 10, 12), until=date(2026, 12, 20), min_words=9,
        near_dedup_threshold=1.0,
    )
    assert [r.review_id for r in kept] == ["start", "end"]
    assert stats.out_of_window == 2


def test_exact_and_near_dedup():
    base = "Withdrawal is stuck for five days and money is not credited to my bank account."
    reviews = [
        _rev(base, rid="orig"),
        _rev(base.lower(), rid="exact"),
        _rev(base + "!", rid="near"),
        _rev("App crashes every morning during market open hours on my Android phone.", rid="diff"),
    ]
    kept, stats = filter_reviews(
        reviews, since=date(2026, 12, 1), until=date(2026, 12, 20), min_words=9,
        near_dedup_threshold=0.95,
    )
    assert [r.review_id for r in kept] == ["orig", "diff"]
    assert stats.exact_dups == 1
    assert stats.near_dups == 1


def test_normalize_drops_identity_and_tags_language():
    raw = RawReview(
        source="play",
        external_id="x1",
        rating=5,
        text="  पैसे   नहीं आए, कृपया मदद करें।  ",
        review_date=datetime(2026, 12, 15, 10, 0, tzinfo=UTC),
        extra={"userName": "Secret User", "lang": "en"},
    )
    rev = normalize_review(raw, use_ner=False)
    assert rev is not None
    assert rev.lang == "hi"
    assert detect_language("Great app for SIP") == "en"
    assert "Secret" not in rev.model_dump_json()


def test_pipeline_ingest_and_clean_end_to_end(tmp_cfg):
    play = tmp_cfg.root / "data" / "raw" / "play"
    play.mkdir(parents=True)
    shutil.copy(FIXTURE, play / "com.nextbillion.groww_public_20261220.csv")

    manifest = build_pipeline(tmp_cfg, IMPLEMENTED).run(WEEK, dry_run=True)
    assert manifest.stages["ingest"].status == "ok"
    assert manifest.stages["clean"].status == "ok"
    assert manifest.stages["clean"].counts["kept"] > 0

    store = RunStore(tmp_cfg.root / "runs", WEEK)
    clean_reviews = store.load_list("reviews.clean.jsonl", Review)
    assert len(clean_reviews) == manifest.stages["clean"].counts["kept"]
    assert all(word_count(r.text_clean) >= 8 for r in clean_reviews)
    raw_text = store.path("reviews.clean.jsonl").read_text(encoding="utf-8")
    assert "@example.com" not in raw_text
    assert "Anil Kumar" not in raw_text

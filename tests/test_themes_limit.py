import shutil
from collections import Counter
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from pulse.config import SeedTheme, ThemeSettings
from pulse.models import Review, Theme
from pulse.orchestrator import build_pipeline
from pulse.stages import IMPLEMENTED
from pulse.store.run_store import RunStore
from pulse.themes.engine import OTHER_LABEL, build_themes
from pulse.themes.label import (
    MAX_DESCRIPTION_WORDS,
    class_keyphrases,
    describe,
    representatives,
)

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic_reviews.csv"
WEEK = "2026-W51"

SEEDS = [
    SeedTheme(label="Trading & Stability", keywords=["order", "chart", "crash", "lag", "intraday"]),
    SeedTheme(label="Payments & Charges", keywords=["withdrawal", "upi", "charges", "brokerage"]),
    SeedTheme(label="Customer Support", keywords=["support", "ticket", "customer care"]),
    SeedTheme(label="Account & KYC", keywords=["kyc", "login", "otp", "account"]),
    SeedTheme(label="Investing & UI", keywords=["sip", "mutual fund", "ipo", "easy", "beginner"]),
]

TEXTS = [
    (1, "App crashes during market open and my intraday order was not executed on time."),
    (2, "Charts lag a lot and the order screen freezes when placing a stop loss."),
    (1, "Withdrawal is stuck for five days and money is not credited to my bank."),
    (2, "Hidden brokerage charges deducted, UPI payment also failed twice this week."),
    (1, "Customer support never replies, my ticket is open for two weeks now."),
    (2, "Customer care keeps closing tickets without resolving the actual problem."),
    (1, "KYC verification failed three times and the OTP for login never arrives."),
    (2, "My account got blocked after login and nobody explains why it happened."),
    (5, "Very easy app for beginners, I started my first SIP in mutual funds here."),
    (4, "Applying for an IPO is simple and the mutual fund section is clean and easy."),
    (1, "Worst app ever, total waste, never ever install this thing again friends."),
    (5, "Wonderful wonderful wonderful, loved it so much, five stars from my side."),
]


def _reviews(items=TEXTS, repeat: int = 1) -> list[Review]:
    out = []
    for r in range(repeat):
        for i, (rating, text) in enumerate(items):
            out.append(Review(
                review_id=f"r{r}-{i}",
                rating=rating,
                text_clean=f"{text} (variant {r})" if repeat > 1 else text,
                review_date=date(2026, 12, 15),
                week=WEEK,
                lang="en",
            ))
    return out


def _settings(**kw) -> ThemeSettings:
    base = {"seeds": SEEDS, "backend": "tfidf"}
    base.update(kw)
    return ThemeSettings(**base)


def _check_invariants(themes: list[Theme], reviews: list[Review], max_themes: int = 5) -> None:
    assert 1 <= len(themes) <= max_themes
    assigned = Counter(rid for t in themes for rid in t.review_ids)
    assert set(assigned) == {r.review_id for r in reviews}
    assert all(c == 1 for c in assigned.values()), "a review was assigned to multiple themes"
    assert sum(t.size for t in themes) == len(reviews)
    assert len({t.theme_id for t in themes}) == len(themes)
    for t in themes:
        assert t.size == len(t.review_ids) > 0
        assert set(t.representative_ids) <= set(t.review_ids)
        assert len(t.description.split()) <= MAX_DESCRIPTION_WORDS
    assert sum(t.share for t in themes) <= 1.0


@pytest.mark.parametrize("repeat", [1, 3, 10])
def test_theme_count_never_exceeds_five(repeat):
    reviews = _reviews(repeat=repeat)
    themes, info = build_themes(reviews, _settings())
    _check_invariants(themes, reviews)
    assert info.backend == "tfidf"
    assert info.mode == ("seed_guided" if len(reviews) >= 30 else "seed_only")


@pytest.mark.parametrize("n", [1, 2, 5])
def test_tiny_inputs(n):
    reviews = _reviews()[:n]
    themes, _ = build_themes(reviews, _settings())
    _check_invariants(themes, reviews)


def test_empty_input_gives_no_themes():
    themes, info = build_themes([], _settings())
    assert themes == []
    assert info.mode == "empty"


def test_seed_assignment_is_meaningful():
    reviews = _reviews(repeat=3)
    themes, _ = build_themes(reviews, _settings())
    by_label = {t.label: set(t.review_ids) for t in themes}
    for r in range(3):
        assert f"r{r}-0" in by_label["Trading & Stability"]
        assert f"r{r}-2" in by_label["Payments & Charges"]
        assert f"r{r}-4" in by_label["Customer Support"]
        assert f"r{r}-6" in by_label["Account & KYC"]
        assert f"r{r}-8" in by_label["Investing & UI"]


def test_theme_ids_follow_seed_order_and_are_deterministic():
    reviews = _reviews(repeat=3)
    a, _ = build_themes(reviews, _settings())
    b, _ = build_themes(reviews, _settings())
    assert a == b
    assert [(t.theme_id, t.label) for t in a] == [
        (f"T{i + 1}", s.label) for i, s in enumerate(SEEDS)
    ]


def test_fewer_seeds_than_max_adds_other_bucket():
    reviews = _reviews(repeat=3)
    themes, _ = build_themes(reviews, _settings(seeds=SEEDS[:2], min_similarity=0.3))
    _check_invariants(themes, reviews)
    labels = [t.label for t in themes]
    assert OTHER_LABEL in labels
    assert len(themes) <= 3


def test_no_seeds_falls_back_to_kmeans():
    reviews = _reviews(repeat=3)
    themes, info = build_themes(reviews, _settings(seeds=[], max_themes=4, top_n=3))
    assert info.mode == "kmeans"
    _check_invariants(themes, reviews, max_themes=4)
    assert all(t.label for t in themes)


def test_too_many_seeds_rejected():
    with pytest.raises(ValueError, match="exceed max_themes"):
        ThemeSettings(seeds=SEEDS, max_themes=4, top_n=3)


def test_plain_string_seeds_still_accepted():
    s = ThemeSettings(seeds=["A", "B"])
    assert [x.label for x in s.seeds] == ["A", "B"]


def test_sentence_backend_requires_extra(monkeypatch):
    monkeypatch.setattr("pulse.themes.embed.sentence_available", lambda: False)
    with pytest.raises(RuntimeError, match="sentence-transformers"):
        build_themes(_reviews(), _settings(backend="sentence"))


def test_description_is_short_and_grounded():
    text = describe(["chart lag", "order execution", "stop loss", "intraday"], 1.8, "x")
    assert len(text.split()) <= MAX_DESCRIPTION_WORDS
    assert "chart lag" in text and "negative" in text
    long_phrases = [f"phrase number {i}" for i in range(10)]
    assert len(describe(long_phrases, 4.5, "").split()) <= MAX_DESCRIPTION_WORDS
    assert describe([], 3.0, "Seed fallback text.") == "Seed fallback text."


def test_keyphrases_prefer_bigrams_and_skip_placeholders():
    texts = ["customer support is slow [txn_id]", "customer support never replies [txn_id]",
             "easy mutual fund investing", "mutual fund sip is easy"]
    phrases = class_keyphrases(texts, np.array([0, 0, 1, 1]), 2, top=3)
    assert "customer support" in phrases[0]
    assert "customer" not in phrases[0]
    assert not any("txn" in p for p in phrases[0])
    assert "mutual fund" in phrases[1]


def test_representatives_are_rating_stratified():
    ratings = np.array([1, 1, 1, 1, 1, 1, 5, 5, 5, 5], dtype=float)
    closeness = np.linspace(1.0, 0.1, 10)
    reps = representatives(np.arange(10), closeness, ratings, n=4)
    assert len(reps) == 4
    assert any(ratings[i] <= 3 for i in reps) and any(ratings[i] >= 4 for i in reps)
    assert reps == sorted(reps, key=lambda i: -closeness[i])


def test_pipeline_themes_stage_end_to_end(tmp_cfg):
    play = tmp_cfg.root / "data" / "raw" / "play"
    play.mkdir(parents=True)
    shutil.copy(FIXTURE, play / "com.nextbillion.groww_public_20261220.csv")
    tmp_cfg.settings.themes.backend = "tfidf"

    manifest = build_pipeline(tmp_cfg, IMPLEMENTED).run(WEEK, dry_run=True)
    assert manifest.stages["themes"].status == "ok"

    store = RunStore(tmp_cfg.root / "runs", WEEK)
    reviews = store.load_list("reviews.clean.jsonl", Review)
    themes = store.load_list("themes.json", Theme)
    _check_invariants(themes, reviews)
    assert manifest.stages["themes"].counts["themes"] == len(themes)

    resumed = build_pipeline(tmp_cfg, IMPLEMENTED).run(WEEK, dry_run=True, from_stage="themes")
    assert resumed.stages["themes"].status == "ok"
    assert store.load_list("themes.json", Theme) == themes

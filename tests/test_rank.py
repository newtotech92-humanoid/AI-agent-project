from datetime import date

import pytest

from pulse.config import QuoteSettings, RankingWeights
from pulse.models import Review, Theme
from pulse.rank.quotes import select_top_with_quotes
from pulse.rank.score import previous_run_week, rank_themes, score, wow_growth
from pulse.store.run_store import RunStore

W = RankingWeights(share=0.5, negativity=0.3, growth=0.2)


def _theme(tid: str, label: str, share: float, avg: float, size: int = 10, **kw) -> Theme:
    return Theme(theme_id=tid, label=label, description="d", share=share, avg_rating=avg,
                 size=size, **kw)


def test_score_hand_calculated():
    # 0.5*0.40 + 0.3*(1 - 2.0/5) + 0.2*0.10 = 0.20 + 0.18 + 0.02 = 0.40
    t = _theme("T1", "A", 0.40, 2.0, wow_growth=0.10)
    assert score(t, W) == pytest.approx(0.40)
    # 0.5*0.25 + 0.3*(1 - 4.5/5) + 0 = 0.125 + 0.03 = 0.155 (no previous run -> growth 0)
    assert score(_theme("T2", "B", 0.25, 4.5), W) == pytest.approx(0.155)
    # negative growth lowers the score: 0.5*0.1 + 0.3*0.6 + 0.2*(-0.05) = 0.05+0.18-0.01
    assert score(_theme("T3", "C", 0.10, 2.0, wow_growth=-0.05), W) == pytest.approx(0.22)


def test_wow_growth_matches_by_label():
    cur = [_theme("T1", "Payments", 0.30, 2.0), _theme("T2", "New theme", 0.10, 2.0)]
    prev = [_theme("T4", "payments", 0.20, 2.0)]
    assert wow_growth(cur, prev) == {"Payments": 0.10, "New theme": 0.10}
    assert wow_growth(cur, None) == {"Payments": None, "New theme": None}


def test_rank_orders_by_score_then_size():
    themes = [
        _theme("T1", "Praise", 0.50, 4.5, size=50),   # 0.25 + 0.03 = 0.28
        _theme("T2", "Support", 0.20, 1.5, size=20),  # 0.10 + 0.21 = 0.31
        _theme("T3", "KYC", 0.20, 1.5, size=25),      # same score, larger
    ]
    ranked = rank_themes(themes, W)
    assert [t.theme_id for t in ranked] == ["T3", "T2", "T1"]
    assert ranked[0].score == pytest.approx(0.31)
    assert themes[0].score == 0.0, "input themes must not be mutated"


def test_previous_run_week(tmp_path):
    runs = tmp_path / "runs"
    for wk in ("2026-W49", "2026-W50", "2026-W52"):
        RunStore(runs, wk).save("themes.json", [_theme("T1", "A", 0.5, 3.0)])
    RunStore(runs, "2026-W48")  # no themes.json
    (runs / ".cache").mkdir()
    assert previous_run_week(runs, "2026-W51") == "2026-W50"
    assert previous_run_week(runs, "2026-W49") is None
    assert previous_run_week(tmp_path / "missing", "2026-W51") is None


def _review(rid: str, text: str, rating: int) -> Review:
    return Review(review_id=rid, rating=rating, text_clean=text, review_date=date(2026, 12, 15),
                  week="2026-W51", lang="en")


def test_top_themes_skip_other_and_themes_without_quotes():
    reviews = {
        "a": _review("a", "Withdrawal has been stuck for six days and support never answers.", 1),
        "b": _review("b", "Customer support closed my ticket without fixing the KYC problem.", 1),
        "c": _review("c", "Easy app for beginners, started my first SIP in a mutual fund here.", 5),
    }
    ranked = [
        _theme("T4", "Other", 0.5, 1.0, review_ids=["a"]),
        _theme("T1", "Payments", 0.3, 1.0, review_ids=["a"]),
        _theme("T2", "Empty quotes", 0.3, 1.0, review_ids=["missing"]),
        _theme("T3", "Support", 0.2, 1.0, review_ids=["b"]),
        _theme("T5", "Investing", 0.2, 4.8, review_ids=["c"]),
    ]
    top, quotes = select_top_with_quotes(ranked, reviews, 3, QuoteSettings())
    assert [t.theme_id for t in top] == ["T1", "T3", "T5"]
    assert [q.theme_id for q in quotes] == ["T1", "T3", "T5"]
    assert all(q.text in reviews[q.review_id].text_clean for q in quotes)


def test_quote_prefers_sentiment_match_and_length():
    pos = "Great app, the withdrawal was super quick for me every single time."
    neg = "My withdrawal is pending for a week and the money is not credited."
    reviews = {
        "pos": _review("pos", pos, 5),
        "short": _review("short", "Withdrawal stuck, very bad.", 1),
        "neg": _review("neg", neg, 1),
    }
    theme = _theme("T1", "Payments", 0.3, 1.8, review_ids=["pos", "short", "neg"],
                   keywords=["withdrawal"])
    _, quotes = select_top_with_quotes([theme], reviews, 1, QuoteSettings())
    assert quotes[0].review_id == "neg"

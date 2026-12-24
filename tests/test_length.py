from datetime import date
from pathlib import Path

from pulse.compose.render import ComposeInput, compose, count_words, date_range_label, render
from pulse.models import ActionIdea, Quote, Theme

TEMPLATES = Path(__file__).parent.parent / "templates"


def _input(desc_words: int = 15, action_words: int = 18, quote_words: int = 20) -> ComposeInput:
    themes = [
        Theme(theme_id=f"T{i}", label=f"Theme {i}", description=" ".join(["desc"] * desc_words),
              size=10, share=0.3, avg_rating=2.5)
        for i in (1, 2, 3)
    ]
    quotes = [
        Quote(theme_id=f"T{i}", review_id=f"r{i}", text=" ".join([f"q{i}"] * quote_words),
              rating=2)
        for i in (1, 2, 3)
    ]
    actions = [
        ActionIdea(text="Product: " + " ".join(["act"] * (action_words - 1)), theme_ids=[f"T{i}"])
        for i in (1, 2, 3)
    ]
    return ComposeInput(
        week="2026-W51", period=(date(2026, 12, 14), date(2026, 12, 20)),
        window=(date(2026, 10, 12), date(2026, 12, 20)), themes=themes, quotes=quotes,
        actions=actions, reviews=1298, avg_rating=3.04, avg_rating_delta=-0.2, themes_total=5,
    )


def test_count_words_excludes_title_markers_and_symbols():
    md = "# Title words here\n\n## Top Themes\n\n1. **Alpha** — 42% of reviews\n- \"a b\" — ★2\n"
    # Top Themes(2) + **Alpha** 42% of reviews(4) + "a b"(2) + ★2(1)
    assert count_words(md) == 9


def test_render_has_fixed_structure():
    md = render(_input(), TEMPLATES)
    lines = md.splitlines()
    assert lines[0] == "# Groww Weekly Review Pulse — Week 2026-W51 (Dec 14–20)"
    assert "Based on 1,298 Play Store reviews (Oct 12–Dec 20) · Avg rating: 3.0★ (Δ −0.2)" in md
    order = [md.index(h) for h in ("## Top Themes", "## What Users Said", "## Action Ideas")]
    assert order == sorted(order)
    assert "1. **Theme 1** — 30% of reviews, 2.5★ — desc" in md
    assert '- "q1 q1' in md and "— ★2, Play Store" in md
    assert md.rstrip().endswith("(Theme 3)")
    assert "\n\n\n" not in md
    assert "## Top Themes\n\n1." in md and "\n\n## What Users Said" in md


def test_under_budget_is_untouched():
    pulse, steps = compose(_input(), TEMPLATES, 250)
    assert steps == []
    assert pulse.word_count == count_words(pulse.markdown) <= 250


def test_shortens_descriptions_before_actions_and_never_quotes():
    inp = _input(desc_words=20, action_words=25, quote_words=45)  # ~300-word body
    full = count_words(render(inp, TEMPLATES))
    assert full > 250
    pulse, steps = compose(inp, TEMPLATES, 250)
    assert pulse.word_count <= 250
    assert steps[0].startswith("descriptions<=15w")
    for q in inp.quotes:
        assert f'"{q.text}"' in pulse.markdown
    assert all(a.text in pulse.markdown for a in pulse.actions)
    assert all(t.description in pulse.markdown for t in pulse.top_themes if t.description)


def test_returns_over_budget_pulse_when_quotes_alone_are_too_long():
    inp = _input(quote_words=90)
    pulse, steps = compose(inp, TEMPLATES, 250)
    assert pulse.word_count > 250
    assert steps[-1] == "descriptions<=0w, actions<=10w"
    for q in inp.quotes:
        assert q.text in pulse.markdown


def test_date_range_label():
    assert date_range_label(date(2026, 12, 14), date(2026, 12, 20)) == "Dec 14–20"
    assert date_range_label(date(2026, 11, 30), date(2026, 12, 6)) == "Nov 30–Dec 6"
    assert date_range_label(date(2026, 12, 28), date(2027, 1, 3)) == "Dec 28, 2026–Jan 3, 2027"

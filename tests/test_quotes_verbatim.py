from datetime import date

from hypothesis import given, settings
from hypothesis import strategies as st

from pulse.config import QuoteSettings
from pulse.models import Review, Theme
from pulse.rank.quotes import best_snippet, select_quote, sentence_spans

_alphabet = st.characters(
    whitelist_categories=("Lu", "Ll", "Nd", "Zs", "Po"), whitelist_characters="\n[]_"
)
texts = st.text(alphabet=_alphabet, min_size=1, max_size=600)
keywords = st.lists(st.text(alphabet="abcdefghij ", min_size=1, max_size=8), max_size=4)


@given(text=texts, kws=keywords, max_chars=st.integers(min_value=20, max_value=300))
@settings(max_examples=300, deadline=None)
def test_best_snippet_is_always_a_substring(text, kws, max_chars):
    snippet = best_snippet(text, kws, max_chars)
    assert snippet in text
    assert len(snippet) <= max_chars


@given(text=texts)
@settings(max_examples=200, deadline=None)
def test_sentence_spans_slice_the_original(text):
    for start, end in sentence_spans(text):
        assert 0 <= start < end <= len(text)
        assert text[start:end].strip() == text[start:end]


@given(
    items=st.lists(st.tuples(texts, st.integers(min_value=1, max_value=5)), min_size=1,
                   max_size=15),
    avg=st.floats(min_value=1, max_value=5),
)
@settings(max_examples=150, deadline=None)
def test_selected_quote_is_verbatim_from_its_review(items, avg):
    reviews = {
        f"r{i}": Review(review_id=f"r{i}", rating=rating, text_clean=text,
                        review_date=date(2026, 12, 15), week="2026-W51")
        for i, (text, rating) in enumerate(items)
    }
    theme = Theme(theme_id="T1", label="X", description="d", review_ids=list(reviews),
                  size=len(reviews), avg_rating=avg, keywords=["app", "money"])
    quote = select_quote(theme, reviews, QuoteSettings())
    if quote is not None:
        source = reviews[quote.review_id]
        assert quote.text in source.text_clean
        assert quote.rating == source.rating
        assert len(quote.text) <= QuoteSettings().max_chars


def test_long_review_is_trimmed_to_whole_sentences():
    text = (
        "I love the SIP feature. " * 3
        + "But my withdrawal has been stuck for nine days now. "
        + "Filler sentence here. " * 15
    )
    snippet = best_snippet(text, ["withdrawal", "stuck"], 120)
    assert snippet in text
    assert "withdrawal has been stuck" in snippet
    assert snippet.endswith(".")

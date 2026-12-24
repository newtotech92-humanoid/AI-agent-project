"""Normalize raw reviews into clean, typed Review models."""

from __future__ import annotations

import re
import unicodedata
from datetime import UTC

from pulse.clean.pii import scrub_text
from pulse.models import RawReview, Review
from pulse.weeks import week_of

_WHITESPACE_RE = re.compile(r"\s+")
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_INDIC_OTHER_RE = re.compile(r"[\u0980-\u0D7F]")
_LATIN_RE = re.compile(r"[A-Za-z]")

# Broad Unicode emoji ranges (emoticons, pictographs, symbols, dingbats, flags, VS16, ZWJ).
_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F5FF"  # Misc Symbols and Pictographs
    "\U0001F600-\U0001F64F"  # Emoticons
    "\U0001F680-\U0001F6FF"  # Transport and Map
    "\U0001F700-\U0001F77F"  # Alchemical Symbols
    "\U0001F780-\U0001F7FF"  # Geometric Shapes Extended
    "\U0001F800-\U0001F8FF"  # Supplemental Arrows-C
    "\U0001F900-\U0001F9FF"  # Supplemental Symbols and Pictographs
    "\U0001FA00-\U0001FAFF"  # Symbols and Pictographs Extended-A
    "\U0001F1E0-\U0001F1FF"  # Regional Indicator Symbols (flags)
    "\U0001F000-\U0001F1DF"  # Mahjong, cards, enclosed alphanumeric supplement
    "\U0001F200-\U0001F2FF"  # Enclosed ideographic supplement
    "\U000E0020-\U000E007F"  # Tag characters (subdivision flags)
    "\u2300-\u23FF"          # Misc Technical (watch, hourglass, play buttons)
    "\u2600-\u26FF"          # Misc Symbols
    "\u2700-\u27BF"          # Dingbats
    "\u2B00-\u2BFF"          # Misc Symbols and Arrows (star, squares, circles)
    "\u20E3"                 # Combining keycap
    "\uFE0F"                 # Variation Selector-16 (emoji presentation)
    "\u200D"                 # Zero Width Joiner (compound emojis)
    "]"
)


def strip_emojis(text: str) -> str:
    """Remove emojis from text."""
    return _EMOJI_RE.sub("", text)


def normalize_text(text: str) -> str:
    """NFC Unicode normalization and whitespace collapsing."""
    nfc = unicodedata.normalize("NFC", text)
    return _WHITESPACE_RE.sub(" ", nfc).strip()


def clamp_rating(rating: int | None) -> int | None:
    if rating is None:
        return None
    return max(1, min(5, int(rating)))


def detect_language(text: str, hint: str | None = None) -> str:
    """Lightweight script-based language tagger (avoids heavy external models)."""
    if _DEVANAGARI_RE.search(text):
        return "hi"
    if _INDIC_OTHER_RE.search(text):
        return "indic"
    if _LATIN_RE.search(text):
        return "en"
    if hint and isinstance(hint, str) and hint.strip():
        return hint.strip().lower()[:8]
    return "und"


def normalize_review(
    raw: RawReview,
    use_ner: bool = True,
    remove_emojis: bool = True,
) -> Review | None:
    """Scrub PII, strip emojis, normalize fields, and build a Review."""
    rating = clamp_rating(raw.rating)
    if rating is None:
        return None

    text_norm = normalize_text(strip_emojis(raw.text) if remove_emojis else raw.text)
    text_clean, pii_count = scrub_text(text_norm, use_ner=use_ner)
    text_clean = normalize_text(text_clean)

    title_clean: str | None = None
    if raw.title:
        t_src = strip_emojis(raw.title) if remove_emojis else raw.title
        t_norm = normalize_text(t_src)
        t_clean, t_pii = scrub_text(t_norm, use_ner=use_ner)
        title_clean = normalize_text(t_clean) or None
        pii_count += t_pii

    dt_utc = (
        raw.review_date.replace(tzinfo=UTC)
        if raw.review_date.tzinfo is None
        else raw.review_date.astimezone(UTC)
    )
    review_date = dt_utc.date()
    lang_hint = raw.extra.get("lang") if isinstance(raw.extra, dict) else None

    # Identity fields in raw.extra are intentionally discarded here.
    return Review(
        review_id=Review.make_id(raw.source, raw.external_id, text_clean),
        store="play",
        rating=rating,
        title_clean=title_clean,
        text_clean=text_clean,
        review_date=review_date,
        week=week_of(review_date),
        lang=detect_language(text_clean, hint=lang_hint),
        app_version=raw.app_version,
        pii_redactions=pii_count,
    )

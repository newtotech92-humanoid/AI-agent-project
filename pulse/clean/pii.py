"""PII redaction for review text: regex patterns + optional spaCy NER."""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

# Ordered from most specific to more general so patterns don't clobber each other.
_PII_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    # URLs (often carry session/auth tokens or user links)
    ("url", re.compile(r"https?://\S+", re.IGNORECASE), "[url]"),
    # Email addresses
    ("email", re.compile(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b"), "[email]"),
    # Indian UPI IDs (e.g. name@okaxis, user@ybl, 9876543210@paytm)
    (
        "upi",
        re.compile(
            r"\b[a-zA-Z0-9._-]{2,}@(?:"
            r"ok(?:axis|hdfcbank|icici|sbi)|ybl|ibl|axl|paytm|upi|apl|sbi|"
            r"hdfcbank|icici|kotak|fbl|indus|barodampay|waaxis|wahdfcbank|waicici|wasbi"
            r")\b",
            re.IGNORECASE,
        ),
        "[upi]",
    ),
    # PAN (5 letters, 4 digits, 1 letter)
    ("pan", re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b"), "[pan]"),
    # IFSC (4 letters, 0, 6 alphanumerics)
    ("ifsc", re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b"), "[ifsc]"),
    # 12-digit Aadhaar-like numbers (with optional spaces or hyphens)
    ("aadhaar", re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b"), "[aadhaar]"),
    # Indian & international phone numbers
    (
        "phone",
        re.compile(
            r"(?<!\d)(?:\+91[\s-]?|0)?[6-9]\d{9}(?!\d)"
            r"|(?<!\d)\+\d{1,3}[\s-]?\d{3,5}[\s-]?\d{4,9}(?!\d)"
        ),
        "[phone]",
    ),
    # Bank account numbers (explicitly labeled or 11-18 digit standalone numbers)
    (
        "account",
        re.compile(
            r"\b(?:a/c|acct|account)[\s#:.-]*\d{9,18}\b|\b\d{11,18}\b",
            re.IGNORECASE,
        ),
        "[account]",
    ),
    # Order / transaction / ticket / UTR / UCC reference IDs
    (
        "txn_id",
        re.compile(
            r"\b(?:order|txn|trans(?:action)?|ticket|ref(?:erence)?|utr|crn|ucc|client[\s_-]?id)"
            r"[\s#:.-]*(?:id|no|num(?:ber)?)?[\s#:.-]*(?=[A-Z0-9-]*\d)[A-Z0-9][A-Z0-9-]{5,}\b",
            re.IGNORECASE,
        ),
        "[txn_id]",
    ),
)

# Conservative self-introduction name pattern (fallback when spaCy model is not installed).
_SELF_INTRO_NAME = re.compile(
    r"(\b(?:i am|i'm|my name is|this is|regards,?|thanks,?)\s+)"
    r"([A-Z][a-z]{1,20}(?:\s+[A-Z][a-z]{1,20}){0,2})\b",
    re.IGNORECASE,
)

# Common words that can follow "I am" / "this is" and are NOT person names.
_NON_NAME_WORDS = frozenset({
    "a", "an", "the", "very", "not", "so", "really", "just", "still", "also",
    "using", "facing", "trying", "having", "getting", "unable", "happy", "unhappy",
    "disappointed", "frustrated", "satisfied", "new", "old", "good", "bad", "worst",
    "best", "great", "nice", "fine", "sorry", "sure", "tired", "sick", "done",
    "waiting", "losing", "investing", "trading", "checking", "looking", "writing",
    "groww", "app", "application", "platform", "service", "support", "team",
})


@lru_cache(maxsize=1)
def _load_spacy_ner() -> Any | None:
    try:
        import spacy

        return spacy.load("en_core_web_sm")
    except Exception:
        return None


def _redact_self_intro_names(text: str) -> tuple[str, int]:
    count = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal count
        prefix, candidate = match.group(1), match.group(2)
        words = candidate.split()
        # Require Title Case on the candidate words and exclude common non-name words.
        if not all(w[0].isupper() and w.lower() not in _NON_NAME_WORDS for w in words):
            return match.group(0)
        count += 1
        return f"{prefix}[name]"

    return _SELF_INTRO_NAME.sub(_replace, text), count


def _redact_spacy_persons(text: str, nlp: Any) -> tuple[str, int]:
    doc = nlp(text)
    spans = [(ent.start_char, ent.end_char) for ent in doc.ents if ent.label_ == "PERSON"]
    if not spans:
        return text, 0
    parts: list[str] = []
    last = 0
    for start, end in spans:
        parts.append(text[last:start])
        parts.append("[name]")
        last = end
    parts.append(text[last:])
    return "".join(parts), len(spans)


def scrub_text(text: str, use_ner: bool = True) -> tuple[str, int]:
    """Redact PII from text and return (redacted_text, total_redactions)."""
    redacted = text
    total = 0

    for _, pattern, replacement in _PII_PATTERNS:
        redacted, n = pattern.subn(replacement, redacted)
        total += n

    redacted, n_intro = _redact_self_intro_names(redacted)
    total += n_intro

    if use_ner:
        nlp = _load_spacy_ner()
        if nlp is not None:
            redacted, n_ner = _redact_spacy_persons(redacted, nlp)
            total += n_ner

    return redacted, total


def detect_pii(text: str) -> list[str]:
    """Return names of any PII patterns still present in text (for final validation)."""
    hits: list[str] = []
    for name, pattern, _ in _PII_PATTERNS:
        if pattern.search(text):
            hits.append(name)
    _, n_intro = _redact_self_intro_names(text)
    if n_intro:
        hits.append("name")
    return hits

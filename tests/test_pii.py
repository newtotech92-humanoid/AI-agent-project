import csv
from pathlib import Path

import pytest

from pulse.clean.pii import detect_pii, scrub_text

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic_reviews.csv"


@pytest.mark.parametrize(
    ("text", "marker", "secret"),
    [
        ("Contact me at rahul.sharma25@gmail.com for help.", "[email]", "rahul.sharma25@gmail.com"),
        ("My number is +91 9800000025 please call.", "[phone]", "9800000025"),
        ("Call me on 9876543210 asap.", "[phone]", "9876543210"),
        ("My PAN ABCDE0025F is not verifying.", "[pan]", "ABCDE0025F"),
        ("Aadhaar 1234 5678 9012 failed eKYC.", "[aadhaar]", "1234 5678 9012"),
        ("Paid via UPI id priya50@okaxis yesterday.", "[upi]", "priya50@okaxis"),
        ("IFSC HDFC0001234 and account 123456789012.", "[ifsc]", "HDFC0001234"),
        ("Bank account 12345678901234 not linked.", "[account]", "12345678901234"),
        ("Raised ticket #GRW987654321 last week.", "[txn_id]", "GRW987654321"),
        ("See screenshot https://example.com/img?token=abc123", "[url]", "token=abc123"),
        ("I am Anil Kumar, please help with KYC.", "[name]", "Anil Kumar"),
    ],
)
def test_pii_patterns_redacted(text: str, marker: str, secret: str):
    cleaned, count = scrub_text(text, use_ner=False)
    assert count >= 1
    assert marker in cleaned
    assert secret not in cleaned
    assert detect_pii(cleaned) == []


def test_normal_review_text_untouched():
    samples = [
        "Withdrawal is stuck for 5 days, money not credited to my bank.",
        "App crashes during market hours, lost a trade because of it.",
        "I am very disappointed with the latest update, charts do not load.",
        "Great experience for mutual funds and IPO applications, SIP took two minutes.",
        "My order executed late and the transaction failed, reference number missing.",
        "Optimize order execution engine to reduce trade-failure incidents.",
    ]
    for s in samples:
        cleaned, count = scrub_text(s, use_ner=False)
        assert cleaned == s
        assert count == 0
        assert detect_pii(cleaned) == []


def test_all_planted_pii_in_synthetic_fixture_redacted():
    rows = list(csv.DictReader(FIXTURE.read_text(encoding="utf-8").splitlines()))
    total_redactions = 0
    for row in rows:
        cleaned, n = scrub_text(row["text"], use_ner=False)
        total_redactions += n
        assert detect_pii(cleaned) == [], f"PII remained in: {cleaned}"
        assert "@gmail.com" not in cleaned
        assert "@okaxis" not in cleaned
        assert "Anil Kumar" not in cleaned
        assert "ABCDE" not in cleaned
    assert total_redactions >= 20

"""Generate tests/fixtures/synthetic_reviews.csv (deterministic).

Run: python tests/fixtures/make_synthetic.py
Contains planted PII (for Phase 3 scrubber tests), duplicates, and malformed rows.
"""

from __future__ import annotations

import csv
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

OUT = Path(__file__).with_name("synthetic_reviews.csv")
END = datetime(2026, 12, 20, 18, 0, tzinfo=UTC)
N = 500

TEMPLATES = {
    "withdrawals": (
        [1, 2, 2, 3],
        [
            "Withdrawal is stuck for {d} days, money not credited to my bank.",
            "Funds withdrawal takes too long, {d} days and still pending.",
            "Why does withdrawal fail every time? Very frustrating.",
        ],
    ),
    "kyc": (
        [1, 2, 3, 4],
        [
            "KYC verification pending for {d} days, cannot start investing.",
            "Onboarding is smooth but KYC rejected without any reason.",
            "Aadhaar eKYC keeps failing at the OTP step.",
        ],
    ),
    "performance": (
        [1, 2, 3],
        [
            "App crashes during market hours, lost a trade because of it.",
            "Very slow at 9:15 am, charts don't load at all.",
            "After the latest update the app freezes on the login screen.",
        ],
    ),
    "support": (
        [1, 2, 3],
        [
            "Customer support never replies, raised a ticket {d} days ago.",
            "No phone support, chatbot is useless for real problems.",
        ],
    ),
    "praise": (
        [4, 5, 5, 5],
        [
            "Best app for mutual funds, very simple and clean UI.",
            "Easy to use, IPO applications are super quick.",
            "Great experience, SIP setup took two minutes.",
        ],
    ),
}

PII_SNIPPETS = [
    " Contact me at rahul.sharma{n}@gmail.com",
    " My number is +91 98{n:08d}",
    " PAN ABCDE{n:04d}F",
    " UPI id priya{n}@okaxis",
    " I am Anil Kumar, please help.",
]


def main() -> None:
    rng = random.Random(42)
    rows = []
    for i in range(N):
        theme = rng.choices(list(TEMPLATES), weights=[25, 20, 20, 10, 25])[0]
        ratings, texts = TEMPLATES[theme]
        text = rng.choice(texts).format(d=rng.randint(2, 20))
        if i % 25 == 0:
            text += rng.choice(PII_SNIPPETS).format(n=i)
        at = END - timedelta(minutes=rng.randint(0, 83 * 24 * 60))  # inside 12-week window
        rows.append({
            "review_id": f"syn-{i:04d}",
            "rating": rng.choice(ratings),
            "text": text,
            "review_date": at.isoformat(),
            "app_version": rng.choice(["7.1.0", "7.2.0", "7.3.1", ""]),
            "thumbs_up": rng.randint(0, 50),
            "lang": "en",
        })

    rows += [
        {**rows[1], "review_id": "dup-0001"},
        {**rows[2], "review_id": "dup-0002"},
        {**rows[3], "review_id": "bad-text", "text": "   "},
        {**rows[4], "review_id": "bad-date", "review_date": "not a date"},
        {**rows[5], "review_id": "bad-rating", "rating": 7},
        {**rows[6], "review_id": "old", "review_date": (END - timedelta(weeks=20)).isoformat()},
    ]

    with OUT.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"wrote {len(rows)} rows to {OUT}")


if __name__ == "__main__":
    main()

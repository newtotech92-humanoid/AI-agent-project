"""Download public Google Play reviews into a CSV export under data/raw/play/.

Uses the public, no-login review listing (same data shown on the Play Store page).
Identity fields (userName, userImage) and developer replies are dropped at download time.
"""

from __future__ import annotations

import csv
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from pulse.logging_setup import get_logger

log = get_logger("pulse.ingest.fetch")

EXPORT_COLUMNS = ("review_id", "rating", "text", "review_date", "app_version", "thumbs_up", "lang")
PAGE_SIZE = 200


@dataclass
class FetchResult:
    path: Path
    written: int
    oldest: datetime | None
    newest: datetime | None
    reached_since: bool


def _to_utc(dt: datetime) -> datetime:
    # google-play-scraper returns naive datetimes in the machine's local time;
    # astimezone() on a naive value interprets it as local time.
    return dt.astimezone(UTC)


def _row(r: dict, lang: str) -> dict:
    return {
        "review_id": r.get("reviewId") or "",
        "rating": r.get("score") or "",
        "text": (r.get("content") or "").replace("\r\n", "\n").strip(),
        "review_date": _to_utc(r["at"]).isoformat(),
        "app_version": r.get("appVersion") or r.get("reviewCreatedVersion") or "",
        "thumbs_up": r.get("thumbsUpCount") or 0,
        "lang": lang,
    }


def fetch_play_reviews(
    package: str,
    out_dir: Path,
    since: date,
    langs: tuple[str, ...] = ("en",),
    country: str = "in",
    max_reviews: int = 30000,
    pause_s: float = 1.0,
    fetch_page: Callable | None = None,
) -> FetchResult:
    """Fetch newest-first until reviews are older than `since` or `max_reviews` is reached."""
    if fetch_page is None:
        from google_play_scraper import Sort, reviews

        def fetch_page(lang: str, token):
            return reviews(
                package, lang=lang, country=country, sort=Sort.NEWEST,
                count=PAGE_SIZE, continuation_token=token,
            )

    since_dt = datetime.combine(since, datetime.min.time(), tzinfo=UTC)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    path = out_dir / f"{package}_public_{stamp}.csv"
    tmp = path.with_suffix(".csv.part")

    seen: set[str] = set()
    written = 0
    oldest = newest = None
    reached_since = True

    with tmp.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=EXPORT_COLUMNS)
        writer.writeheader()
        for lang in langs:
            token, lang_done, pages = None, False, 0
            while not lang_done:
                batch, token = fetch_page(lang, token)
                pages += 1
                if not batch:
                    break
                for r in batch:
                    at = _to_utc(r["at"])
                    if at < since_dt:
                        lang_done = True
                        continue
                    rid = r.get("reviewId")
                    if rid in seen:
                        continue
                    seen.add(rid)
                    writer.writerow(_row(r, lang))
                    written += 1
                    oldest = at if oldest is None or at < oldest else oldest
                    newest = at if newest is None or at > newest else newest
                    if written >= max_reviews:
                        lang_done, reached_since = True, False
                        break
                if pages % 10 == 0:
                    log.info("fetch progress", extra={"lang": lang, "pages": pages,
                                                      "written": written, "oldest": oldest})
                if token is None or getattr(token, "token", "") is None:
                    break
                if not lang_done:
                    time.sleep(pause_s)
            if written >= max_reviews:
                break

    tmp.replace(path)
    log.info("fetch finished", extra={"path": str(path), "written": written,
                                      "oldest": oldest, "newest": newest})
    return FetchResult(path, written, oldest, newest, reached_since)


def default_since(today: date, weeks: int) -> date:
    return today - timedelta(weeks=weeks)

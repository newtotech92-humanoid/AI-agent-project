"""Review source protocol and shared tabular (CSV/JSON) export reader."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Protocol

from pulse.config import SourceConfig
from pulse.logging_setup import get_logger
from pulse.models import RawReview, SourceType

log = get_logger("pulse.ingest")

_DATE_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d/%m/%Y %H:%M", "%d/%m/%Y", "%m/%d/%Y")


class ReviewSource(Protocol):
    name: str

    def fetch(self, since: date, until: date) -> Iterable[RawReview]: ...


@dataclass
class IngestStats:
    files: int = 0
    rows: int = 0
    accepted: int = 0
    out_of_window: int = 0
    skipped: dict[str, int] = field(default_factory=dict)

    def skip(self, reason: str) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + 1


def decode_bytes(data: bytes, encoding: str = "auto") -> str:
    if encoding != "auto":
        return data.decode(encoding)
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252")


def parse_datetime(value: Any) -> datetime:
    """Parse common export date formats. Naive values are treated as UTC."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, int | float):
        dt = datetime.fromtimestamp(value / 1000 if value > 1e11 else value, UTC)
    else:
        s = str(value).strip()
        if not s:
            raise ValueError("empty date")
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            for fmt in _DATE_FORMATS:
                try:
                    dt = datetime.strptime(s, fmt)
                    break
                except ValueError:
                    continue
            else:
                raise ValueError(f"unrecognized date '{s}'") from None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def parse_rating(value: Any) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    r = int(float(value))
    if not 1 <= r <= 5:
        raise ValueError(f"rating out of range: {r}")
    return r


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def read_records(path: Path, encoding: str = "auto") -> Iterator[dict[str, Any]]:
    """Yield rows from a CSV, JSON array, or JSONL file."""
    text = decode_bytes(path.read_bytes(), encoding)
    suffix = path.suffix.lower()
    if suffix == ".csv":
        yield from csv.DictReader(io.StringIO(text))
    elif suffix == ".jsonl":
        for line in text.splitlines():
            if line.strip():
                yield json.loads(line)
    elif suffix == ".json":
        data = json.loads(text)
        if isinstance(data, dict):
            data = data.get("reviews", [])
        yield from data
    else:
        raise ValueError(f"unsupported file type: {path.name}")


class TabularExportSource:
    """Reads local CSV/JSON review exports using a column mapping from sources.yaml."""

    source_type: SourceType = "file"

    def __init__(self, cfg: SourceConfig, root: Path):
        self.cfg = cfg
        self.name = cfg.name
        self.dir = cfg.path if cfg.path.is_absolute() else root / cfg.path
        self.stats = IngestStats()

    def files(self) -> list[Path]:
        if self.dir.is_file():
            return [self.dir]
        found = {p for pattern in self.cfg.patterns for p in self.dir.glob(pattern) if p.is_file()}
        return sorted(found)

    def fetch(self, since: date, until: date) -> Iterator[RawReview]:
        self.stats = IngestStats()
        cols = self.cfg.columns
        mapped = set(cols.values())
        for path in self.files():
            self.stats.files += 1
            try:
                records = list(read_records(path, self.cfg.encoding))
            except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as e:
                log.warning("unreadable file", extra={"file": path.name, "error": str(e)})
                self.stats.skip("unreadable_file")
                continue
            for rec in records:
                self.stats.rows += 1
                review = self._to_review(rec, cols, mapped)
                if review is None:
                    continue
                if not since <= review.review_date.date() <= until:
                    self.stats.out_of_window += 1
                    continue
                self.stats.accepted += 1
                yield review
        log.info("source read", extra={"source": self.name, **self.stats.__dict__})

    def _to_review(
        self, rec: dict[str, Any], cols: dict[str, str], mapped: set[str]
    ) -> RawReview | None:
        text = _clean(rec.get(cols["text"]))
        if not text:
            self.stats.skip("missing_text")
            return None
        try:
            review_date = parse_datetime(rec.get(cols["review_date"]))
        except ValueError:
            self.stats.skip("bad_date")
            return None
        try:
            rating = parse_rating(rec.get(cols["rating"])) if "rating" in cols else None
        except ValueError:
            self.stats.skip("bad_rating")
            return None

        def get(key: str) -> str | None:
            return _clean(rec.get(cols[key])) if key in cols else None

        return RawReview(
            source=self.source_type,
            external_id=get("external_id"),
            rating=rating,
            title=get("title"),
            text=text,
            review_date=review_date,
            app_version=get("app_version"),
            extra={k: v for k, v in rec.items() if k not in mapped and k in self.cfg.keep_extra},
        )

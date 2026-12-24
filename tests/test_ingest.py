import csv
import json
import shutil
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from pulse.config import SourceConfig
from pulse.ingest.base import decode_bytes, parse_datetime, parse_rating
from pulse.ingest.play_export import PlayStoreExportSource
from pulse.ingest.play_fetch import EXPORT_COLUMNS, fetch_play_reviews
from pulse.ingest.stage import NoReviewsError, build_sources, ingest
from pulse.orchestrator import RunContext, build_pipeline
from pulse.stages import IMPLEMENTED
from pulse.store.run_store import RunStore

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic_reviews.csv"
WEEK = "2026-W51"
WINDOW = (date(2026, 9, 28), date(2026, 12, 20))  # 12 weeks ending 2026-W51


def _public_source(path: Path) -> SourceConfig:
    return SourceConfig(
        name="play_public", type="play_export", path=path, patterns=["*_public_*.csv"],
        columns={"external_id": "review_id", "rating": "rating", "text": "text",
                 "review_date": "review_date", "app_version": "app_version"},
        keep_extra=["thumbs_up", "lang"],
    )


@pytest.fixture
def play_dir(tmp_path: Path) -> Path:
    d = tmp_path / "data" / "raw" / "play"
    d.mkdir(parents=True)
    shutil.copy(FIXTURE, d / "com.nextbillion.groww_public_20261220.csv")
    return d


def test_reads_synthetic_fixture(play_dir: Path, tmp_path: Path):
    src = PlayStoreExportSource(_public_source(play_dir), tmp_path)
    reviews = list(src.fetch(*WINDOW))

    assert src.stats.files == 1
    assert src.stats.rows == 506
    assert src.stats.skipped == {"missing_text": 1, "bad_date": 1, "bad_rating": 1}
    assert src.stats.out_of_window == 1
    assert len(reviews) == src.stats.accepted == 502
    r = reviews[0]
    assert r.source == "play" and r.external_id == "syn-0000"
    assert r.review_date.tzinfo is not None
    assert set(r.extra) <= {"thumbs_up", "lang"}


def test_window_filter_inclusive(play_dir: Path, tmp_path: Path):
    src = PlayStoreExportSource(_public_source(play_dir), tmp_path)
    reviews = list(src.fetch(date(2026, 12, 14), date(2026, 12, 20)))
    assert reviews
    assert all(date(2026, 12, 14) <= r.review_date.date() <= date(2026, 12, 20) for r in reviews)


def test_play_console_utf16_csv(tmp_path: Path):
    path = tmp_path / "reviews_reviews_com.nextbillion.groww_202612.csv"
    header = ["Review Link", "Star Rating", "Review Title", "Review Text",
              "Review Last Update Date", "App Version Name", "Reviewer Language"]
    rows = [header,
            ["https://x/1", "1", "", "पैसे नहीं आए, withdrawal stuck", "2026-12-15T10:00:00Z",
             "7.3.1", "hi"]]
    with path.open("w", encoding="utf-16", newline="") as f:
        csv.writer(f).writerows(rows)

    cfg = SourceConfig(
        name="play_console", type="play_export", path=tmp_path,
        patterns=["reviews_reviews_*.csv"],
        columns={"external_id": "Review Link", "rating": "Star Rating", "title": "Review Title",
                 "text": "Review Text", "review_date": "Review Last Update Date",
                 "app_version": "App Version Name"},
    )
    reviews = list(PlayStoreExportSource(cfg, tmp_path).fetch(*WINDOW))
    assert len(reviews) == 1
    assert reviews[0].text.startswith("पैसे")
    assert reviews[0].title is None
    assert reviews[0].extra == {}


def test_json_and_jsonl(tmp_path: Path):
    rec = {"review_id": "j1", "rating": 4, "text": "Nice", "review_date": "2026-12-01"}
    (tmp_path / "a_public_1.json").write_text(json.dumps([rec]), encoding="utf-8")
    cfg = _public_source(tmp_path).model_copy(update={"patterns": ["*.json", "*.jsonl"]})
    (tmp_path / "b_public_2.jsonl").write_text(
        json.dumps({**rec, "review_id": "j2"}) + "\n", encoding="utf-8"
    )
    reviews = list(PlayStoreExportSource(cfg, tmp_path).fetch(*WINDOW))
    assert sorted(r.external_id for r in reviews) == ["j1", "j2"]


def test_identity_columns_never_kept(tmp_path: Path):
    path = tmp_path / "x_public_1.csv"
    path.write_text(
        "review_id,userName,userImage,rating,text,review_date\n"
        "r1,Anil Kumar,https://img/a.png,2,Slow app,2026-12-10\n",
        encoding="utf-8",
    )
    [r] = PlayStoreExportSource(_public_source(tmp_path), tmp_path).fetch(*WINDOW)
    assert "Anil" not in r.model_dump_json()


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-12-15T10:00:00Z", datetime(2026, 12, 15, 10, tzinfo=UTC)),
        ("2026-12-15T15:30:00+05:30", datetime(2026, 12, 15, 10, tzinfo=UTC)),
        ("2026-12-15 10:00:00", datetime(2026, 12, 15, 10, tzinfo=UTC)),
        ("15/12/2026", datetime(2026, 12, 15, tzinfo=UTC)),
        (1797328800, datetime(2026, 12, 15, 10, tzinfo=UTC)),
    ],
)
def test_parse_datetime(value, expected):
    assert parse_datetime(value) == expected


def test_parse_rating():
    assert parse_rating("4") == 4
    assert parse_rating("5.0") == 5
    assert parse_rating("") is None
    with pytest.raises(ValueError):
        parse_rating("0")


def test_decode_bytes():
    assert decode_bytes("hé".encode("utf-16")) == "hé"
    assert decode_bytes("\ufeffhé".encode()) == "hé"
    assert decode_bytes("hé".encode("cp1252")) == "hé"


def test_ingest_stage_puts_reviews_in_memory_only(play_dir: Path, tmp_cfg):
    store = RunStore(tmp_cfg.root / "runs", WEEK)
    ctx = RunContext(tmp_cfg, WEEK, WINDOW, store)
    result = ingest(ctx)

    assert result.counts["raw_reviews"] == len(ctx.state["raw_reviews"])
    assert result.counts["play_public.files"] == 1
    assert result.counts["play_console.files"] == 0
    assert not any(p.suffix == ".jsonl" for p in store.dir.iterdir())


def test_ingest_stage_no_data(tmp_cfg):
    ctx = RunContext(tmp_cfg, WEEK, WINDOW, RunStore(tmp_cfg.root / "runs", WEEK))
    with pytest.raises(NoReviewsError, match="pulse fetch"):
        ingest(ctx)


def test_pipeline_dry_run_with_ingest(play_dir: Path, tmp_cfg):
    m = build_pipeline(tmp_cfg, IMPLEMENTED).run(WEEK, dry_run=True)
    assert m.stages["ingest"].status == "ok"
    assert m.stages["ingest"].counts["raw_reviews"] > 400


def test_build_sources_from_config(tmp_cfg):
    names = [s.name for s in build_sources(tmp_cfg)]
    assert names == ["play_public", "play_console"]


class _Token:
    def __init__(self, token):
        self.token = token


def _fake_pages(pages):
    calls = {"n": 0}

    def fetch_page(lang, token):
        i = calls["n"]
        calls["n"] += 1
        batch = pages[i] if i < len(pages) else []
        return batch, _Token("next" if i + 1 < len(pages) else None)

    return fetch_page


def _r(rid, at):
    return {"reviewId": rid, "score": 3, "content": "ok", "at": at, "appVersion": "7.0",
            "thumbsUpCount": 1, "userName": "Secret Name", "userImage": "https://img",
            "replyContent": "Hi Secret Name"}


def test_fetch_stops_at_since_and_drops_identity(tmp_path: Path):
    pages = [
        [_r("a", datetime(2026, 12, 19, tzinfo=UTC)), _r("b", datetime(2026, 12, 10, tzinfo=UTC))],
        [_r("b", datetime(2026, 12, 10, tzinfo=UTC)), _r("c", datetime(2026, 9, 1, tzinfo=UTC))],
        [_r("d", datetime(2026, 8, 1, tzinfo=UTC))],
    ]
    res = fetch_play_reviews(
        "com.nextbillion.groww", tmp_path, since=date(2026, 9, 28),
        pause_s=0, fetch_page=_fake_pages(pages),
    )
    text = res.path.read_text(encoding="utf-8")
    rows = list(csv.DictReader(text.splitlines()))

    assert res.written == 2 and res.reached_since
    assert [r["review_id"] for r in rows] == ["a", "b"]
    assert tuple(rows[0]) == EXPORT_COLUMNS
    assert "Secret" not in text and "img" not in text
    assert not list(tmp_path.glob("*.part"))


def test_fetch_respects_max_reviews(tmp_path: Path):
    pages = [[_r(str(i), datetime(2026, 12, 19, tzinfo=UTC)) for i in range(5)]]
    res = fetch_play_reviews(
        "pkg", tmp_path, since=date(2026, 9, 28), max_reviews=3,
        pause_s=0, fetch_page=_fake_pages(pages),
    )
    assert res.written == 3 and not res.reached_since

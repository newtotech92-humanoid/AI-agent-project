"""Copy a validated week into the read-only snapshot folder that is deployed with the dashboard."""

from __future__ import annotations

import shutil
from pathlib import Path

from pulse.config import AppConfig
from pulse.models import PublishRecord, ValidationReport
from pulse.weeks import parse_week

DEFAULT_EXPORT_DIR = Path("deploy_data/runs")
EXPORT_FILES = ("pulse.json", "pulse.md", "ranking.json", "validation.json")


class ExportError(Exception):
    pass


def export_week(cfg: AppConfig, week: str, out_dir: Path | None = None) -> list[Path]:
    """Copy only what the page reads. publish.json is included (errors and recipient stripped)
    as the starting state for Redis, so already-published weeks aren't published again."""
    parse_week(week)
    src = cfg.resolve(cfg.settings.paths.runs_dir) / week
    missing = [n for n in EXPORT_FILES if not (src / n).is_file()]
    if missing:
        raise ExportError(f"{week} is missing {', '.join(missing)}; run the pipeline first")
    report = ValidationReport.model_validate_json(
        (src / "validation.json").read_text(encoding="utf-8"))
    if not report.passed:
        raise ExportError(f"{week} failed validation; fix it before exporting")

    dst = cfg.resolve(out_dir or DEFAULT_EXPORT_DIR) / week
    dst.mkdir(parents=True, exist_ok=True)
    written = []
    for name in EXPORT_FILES:
        shutil.copyfile(src / name, dst / name)
        written.append(dst / name)

    publish = src / "publish.json"
    if publish.is_file():
        record = PublishRecord.model_validate_json(publish.read_text(encoding="utf-8"))
        record.errors, record.notes, record.email_to = [], [], None
        (dst / "publish.json").write_text(record.model_dump_json(indent=2), encoding="utf-8")
        written.append(dst / "publish.json")
    elif (dst / "publish.json").exists():
        (dst / "publish.json").unlink()
    return written

"""Per-run artifact persistence under runs/<week>/."""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, TypeAdapter

from pulse.models import Manifest
from pulse.weeks import parse_week

T = TypeVar("T", bound=BaseModel)

MANIFEST = "manifest.json"


class ArtifactNotFound(FileNotFoundError):
    pass


class RunStore:
    """Reads and writes stage artifacts. Format is chosen by extension: .json, .jsonl, .md."""

    def __init__(self, runs_dir: Path, week: str, create: bool = True):
        parse_week(week)
        self.week = week
        self.dir = Path(runs_dir) / week
        if create:
            self.dir.mkdir(parents=True, exist_ok=True)

    def path(self, name: str) -> Path:
        return self.dir / name

    def exists(self, name: str) -> bool:
        return self.path(name).is_file()

    def save(self, name: str, obj: BaseModel | Iterable[BaseModel] | str) -> Path:
        suffix = Path(name).suffix
        if suffix == ".jsonl":
            text = "".join(m.model_dump_json() + "\n" for m in obj)  # type: ignore[union-attr]
        elif suffix == ".json":
            if isinstance(obj, BaseModel):
                text = obj.model_dump_json(indent=2)
            else:
                text = json.dumps([m.model_dump(mode="json") for m in obj], indent=2)  # type: ignore[union-attr]
        elif suffix == ".md":
            if not isinstance(obj, str):
                raise TypeError(f"{name}: markdown artifacts must be str")
            text = obj
        else:
            raise ValueError(f"unsupported artifact type: {name}")
        return self._atomic_write(self.path(name), text)

    def load(self, name: str, model: type[T]) -> T:
        return model.model_validate_json(self._read(name))

    def load_list(self, name: str, model: type[T]) -> list[T]:
        text = self._read(name)
        if name.endswith(".jsonl"):
            return [model.model_validate_json(line) for line in text.splitlines() if line.strip()]
        return TypeAdapter(list[model]).validate_json(text)

    def load_text(self, name: str) -> str:
        return self._read(name)

    def save_manifest(self, manifest: Manifest) -> Path:
        return self.save(MANIFEST, manifest)

    def load_manifest(self) -> Manifest | None:
        return self.load(MANIFEST, Manifest) if self.exists(MANIFEST) else None

    def _read(self, name: str) -> str:
        p = self.path(name)
        if not p.is_file():
            raise ArtifactNotFound(f"artifact not found: {p}")
        return p.read_text(encoding="utf-8")

    @staticmethod
    def _atomic_write(path: Path, text: str) -> Path:
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return path

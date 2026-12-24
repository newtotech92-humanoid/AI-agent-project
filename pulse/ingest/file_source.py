"""Generic CSV/JSON review file driven by a column mapping."""

from __future__ import annotations

from pulse.ingest.base import TabularExportSource


class FileSource(TabularExportSource):
    source_type = "file"

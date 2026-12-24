"""Google Play review exports (public download or Play Console CSV)."""

from __future__ import annotations

from pulse.ingest.base import TabularExportSource


class PlayStoreExportSource(TabularExportSource):
    source_type = "play"

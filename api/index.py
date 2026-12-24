"""Vercel Python function: serves the whole dashboard (all paths are rewritten here)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pulse.dashboard.wsgi import create_app  # noqa: E402
from pulse.logging_setup import setup_logging  # noqa: E402

setup_logging()
app = create_app()

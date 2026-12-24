"""Implemented stage functions, keyed by stage name. Unlisted stages run as no-op stubs."""

from __future__ import annotations

from pulse.actions.stage import actions
from pulse.clean.stage import clean
from pulse.compose.stage import compose_stage
from pulse.ingest.stage import ingest
from pulse.mcp.stage import publish_stage
from pulse.orchestrator import StageFn
from pulse.rank.stage import rank
from pulse.themes.stage import themes
from pulse.validate.stage import validate

IMPLEMENTED: dict[str, StageFn] = {
    "ingest": ingest,
    "clean": clean,
    "themes": themes,
    "rank": rank,
    "actions": actions,
    "compose": compose_stage,
    "validate": validate,
    "publish": publish_stage,
}

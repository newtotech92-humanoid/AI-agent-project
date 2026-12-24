"""Resolve logical publish actions (e.g. `docs.append`) to concrete MCP tool calls."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pulse.config import ToolMap


@dataclass(frozen=True)
class ResolvedCall:
    action: str
    server: str
    tool: str
    arguments: dict[str, Any]


def has_action(tool_map: ToolMap, action: str) -> bool:
    return action in tool_map.actions


def resolve(tool_map: ToolMap, action: str, logical_args: dict[str, Any]) -> ResolvedCall:
    if action not in tool_map.actions:
        raise KeyError(f"tool_map has no mapping for '{action}'")
    m = tool_map.actions[action]
    args = {**m.defaults, **{m.args.get(k, k): v for k, v in logical_args.items()}}
    return ResolvedCall(action=action, server=m.server, tool=m.tool, arguments=args)

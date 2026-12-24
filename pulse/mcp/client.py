"""MCP client: connect over Streamable HTTP or stdio, discover tools, call them.

Connecting (initialize + list_tools) is retried with exponential backoff, which also covers
hosted servers that cold-start. Tool calls are NOT retried automatically: appending to a doc
or sending an email is not idempotent, so a timeout must not cause a duplicate.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any

from pulse.config import MCPServerConfig
from pulse.logging_setup import get_logger

log = get_logger("pulse.mcp")

_ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class MCPError(Exception):
    pass


class ToolCallError(MCPError):
    def __init__(self, tool: str, message: str):
        super().__init__(f"tool '{tool}' failed: {message}")
        self.tool = tool


def expand_env(value: str) -> str:
    def repl(m: re.Match[str]) -> str:
        v = os.getenv(m.group(1))
        if not v:
            raise MCPError(f"environment variable {m.group(1)} is not set (needed by mcp.json)")
        return v

    return _ENV_REF.sub(repl, value)


@dataclass
class ToolResult:
    text: str
    data: dict[str, Any]


def _parse_result(tool: str, result: Any) -> ToolResult:
    texts = [getattr(c, "text", "") for c in (getattr(result, "content", None) or [])]
    text = "\n".join(t for t in texts if t)
    if getattr(result, "is_error", False):
        raise ToolCallError(tool, text or "unknown error")
    data = getattr(result, "structured_content", None) or {}
    if not data and text:
        try:
            parsed = json.loads(text)
            data = parsed if isinstance(parsed, dict) else {}
        except ValueError:
            data = {}
    return ToolResult(text=text, data=dict(data))


class MCPSession:
    def __init__(self, name: str, session: Any, tools: list[Any], timeout: float):
        self.name = name
        self._session = session
        self.tools = {t.name: t for t in tools}
        self._timeout = timeout

    def has_tool(self, tool: str) -> bool:
        return tool in self.tools

    async def call(self, tool: str, arguments: dict[str, Any]) -> ToolResult:
        if tool not in self.tools:
            raise MCPError(
                f"server '{self.name}' has no tool '{tool}'; available: {sorted(self.tools)}"
            )
        log.info("mcp tool call", extra={"server": self.name, "tool": tool,
                                         "arg_names": sorted(arguments)})
        try:
            result = await asyncio.wait_for(
                self._session.call_tool(tool, arguments), timeout=self._timeout
            )
        except TimeoutError as e:
            raise ToolCallError(tool, f"timed out after {self._timeout:.0f}s; the call may or "
                                      "may not have been applied, check before re-running") from e
        return _parse_result(tool, result)


async def _open(stack: AsyncExitStack, cfg: MCPServerConfig) -> tuple[Any, Any]:
    if cfg.transport == "stdio":
        from mcp import StdioServerParameters
        from mcp.client.stdio import stdio_client

        params = StdioServerParameters(
            command=cfg.command or "", args=cfg.args,
            env={**os.environ, **{k: expand_env(v) for k, v in cfg.env.items()}},
        )
        return await stack.enter_async_context(stdio_client(params))
    if cfg.transport == "http":
        import httpx2
        from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

        http = create_mcp_http_client(
            headers={k: expand_env(v) for k, v in cfg.headers.items()},
            timeout=httpx2.Timeout(cfg.timeout_seconds),
        )
        await stack.enter_async_context(http)
        return await stack.enter_async_context(
            streamable_http_client(cfg.url or "", http_client=http, terminate_on_close=False)
        )
    raise MCPError(f"unsupported MCP transport '{cfg.transport}'")


@asynccontextmanager
async def connect(
    name: str, cfg: MCPServerConfig, backoff_seconds: float = 2.0
) -> AsyncIterator[MCPSession]:
    """Open a session and list tools, retrying up to `cfg.connect_retries` times."""
    from mcp import ClientSession

    last: BaseException | None = None
    for attempt in range(1, cfg.connect_retries + 1):
        stack = AsyncExitStack()
        try:
            read, write = await _open(stack, cfg)
            session = await stack.enter_async_context(ClientSession(read, write))
            await asyncio.wait_for(session.initialize(), timeout=cfg.timeout_seconds)
            listed = await asyncio.wait_for(session.list_tools(), timeout=cfg.timeout_seconds)
        except MCPError:
            await stack.aclose()
            raise
        except Exception as e:
            last = e
            try:
                await stack.aclose()
            except Exception:
                pass
            log.warning("mcp connect failed", extra={
                "server": name, "attempt": attempt, "error": f"{type(e).__name__}: {e}"})
            if attempt < cfg.connect_retries:
                await asyncio.sleep(backoff_seconds * 2 ** (attempt - 1))
            continue

        log.info("mcp connected", extra={"server": name,
                                         "tools": sorted(t.name for t in listed.tools)})
        try:
            yield MCPSession(name, session, listed.tools, cfg.timeout_seconds)
        finally:
            await stack.aclose()
        return
    raise MCPError(f"could not connect to MCP server '{name}' after {cfg.connect_retries} "
                   f"attempts: {type(last).__name__}: {last}")

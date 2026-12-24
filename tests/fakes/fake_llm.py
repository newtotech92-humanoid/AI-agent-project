"""A fake OpenAI-compatible chat client that records requests and returns scripted replies."""

from __future__ import annotations

import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any


def _allowed_theme_ids(kwargs: dict[str, Any]) -> list[str]:
    fmt = kwargs.get("response_format", {})
    try:
        items = fmt["json_schema"]["schema"]["properties"]["actions"]["items"]
        return items["properties"]["theme_ids"]["items"]["enum"]
    except (KeyError, TypeError):
        return ["T1", "T2", "T3"]


def valid_actions(kwargs: dict[str, Any]) -> str:
    ids = _allowed_theme_ids(kwargs)
    return json.dumps({"actions": [
        {"text": f"Product: fix the top issue in {tid} and cut related 1-star reviews by 20%.",
         "theme_ids": [tid]}
        for tid in (ids * 3)[:3]
    ]})


class FakeLLMClient:
    """`replies` are strings or callables(kwargs) -> str, consumed in order; the last repeats."""

    def __init__(self, replies: list[str | Callable[[dict[str, Any]], str]] | None = None):
        self.replies = replies or [valid_actions]
        self.requests: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> Any:
        self.requests.append(kwargs)
        reply = self.replies[min(len(self.requests) - 1, len(self.replies) - 1)]
        content = reply(kwargs) if callable(reply) else reply
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content),
                                     finish_reason="stop")],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=50),
        )

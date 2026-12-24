"""Thin LLM gateway over an OpenAI-compatible chat API (Groq by default).

Structured JSON output, low temperature, re-asks with validation feedback, and a response
cache keyed by (prompt_version, model, input hash).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from pydantic import ValidationError

from pulse.config import LLMSettings
from pulse.logging_setup import get_logger

log = get_logger("pulse.llm")

T = TypeVar("T")

_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)


class LLMError(Exception):
    pass


@dataclass
class LLMUsage:
    calls: int = 0
    cache_hits: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    attempts: int = 0

    def as_counts(self, prefix: str = "llm.") -> dict[str, int]:
        return {f"{prefix}{k}": v for k, v in self.__dict__.items()}


def _parse_json(content: str) -> Any:
    return json.loads(_FENCE.sub("", content or "").strip())


def _error_text(e: Exception) -> str:
    if isinstance(e, ValidationError):
        return "; ".join(
            f"{'.'.join(str(p) for p in err['loc']) or '<root>'}: {err['msg']}"
            for err in e.errors()
        )
    return str(e)


class LLMGateway:
    def __init__(self, settings: LLMSettings, cache_dir: Path | None = None, client: Any = None):
        self.settings = settings
        self.cache_dir = cache_dir if settings.cache else None
        self._client = client
        self.usage = LLMUsage()

    @property
    def client(self) -> Any:
        if self._client is None:
            key = os.getenv(self.settings.api_key_env)
            if not key:
                raise LLMError(
                    f"{self.settings.api_key_env} is not set; add it to .env "
                    f"(provider: {self.settings.provider})"
                )
            from openai import OpenAI

            self._client = OpenAI(
                api_key=key,
                base_url=self.settings.base_url,
                timeout=self.settings.timeout_seconds,
                max_retries=3,
            )
        return self._client

    def complete_json(
        self,
        *,
        system: str,
        user: str,
        schema_name: str,
        schema: dict[str, Any],
        prompt_version: str,
        validate: Callable[[Any], T],
    ) -> T:
        """Call the model until `validate(parsed_json)` succeeds, up to 1 + max_retries times.

        `validate` should raise ValueError / ValidationError with a readable message; that
        message is sent back to the model on the next attempt.
        """
        key = self._cache_key(prompt_version, system, user, schema)
        cached = self._cache_get(key)
        if cached is not None:
            try:
                result = validate(_parse_json(cached))
                self.usage.cache_hits += 1
                log.info("llm cache hit", extra={"prompt_version": prompt_version})
                return result
            except (ValueError, ValidationError):
                log.warning("ignoring invalid cached llm response", extra={"key": key[:12]})

        messages: list[dict[str, str]] = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        errors: list[str] = []
        for attempt in range(1 + self.settings.max_retries):
            self.usage.attempts += 1
            content = self._call(messages, schema_name, schema)
            try:
                result = validate(_parse_json(content))
            except (ValueError, ValidationError) as e:
                err = _error_text(e)
                errors.append(err)
                log.warning("llm output invalid", extra={"attempt": attempt + 1, "error": err})
                messages += [
                    {"role": "assistant", "content": content or ""},
                    {"role": "user", "content": (
                        "Your previous answer was invalid:\n"
                        f"{err}\n"
                        "Return corrected JSON only, following every rule."
                    )},
                ]
                continue
            self._cache_put(key, content)
            return result
        raise LLMError(
            f"model output failed validation after {len(errors)} attempts: {errors[-1]}"
        )

    def _call(self, messages: list[dict[str, str]], schema_name: str, schema: dict) -> str:
        s = self.settings
        kwargs: dict[str, Any] = {
            "model": s.model,
            "messages": messages,
            "temperature": s.temperature,
            "max_completion_tokens": s.max_completion_tokens,
        }
        if s.reasoning_effort:
            kwargs["reasoning_effort"] = s.reasoning_effort
        if s.response_format == "json_schema":
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "schema": schema, "strict": True},
            }
        else:
            kwargs["response_format"] = {"type": "json_object"}

        try:
            resp = self.client.chat.completions.create(**kwargs)
        except LLMError:
            raise
        except Exception as e:
            raise LLMError(f"{s.provider} request failed: {type(e).__name__}: {e}") from e

        self.usage.calls += 1
        usage = getattr(resp, "usage", None)
        if usage is not None:
            self.usage.prompt_tokens += getattr(usage, "prompt_tokens", 0) or 0
            self.usage.completion_tokens += getattr(usage, "completion_tokens", 0) or 0
        choice = resp.choices[0]
        content = choice.message.content or ""
        log.info("llm call", extra={
            "model": s.model, "finish_reason": getattr(choice, "finish_reason", None),
            "prompt_tokens": getattr(usage, "prompt_tokens", None),
            "completion_tokens": getattr(usage, "completion_tokens", None),
        })
        return content

    def _cache_key(self, prompt_version: str, system: str, user: str, schema: dict) -> str:
        payload = json.dumps(
            {"v": prompt_version, "model": self.settings.model, "system": system,
             "user": user, "schema": schema},
            sort_keys=True, ensure_ascii=False,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _cache_get(self, key: str) -> str | None:
        if self.cache_dir is None:
            return None
        path = self.cache_dir / f"{key}.json"
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8")).get("content")

    def _cache_put(self, key: str, content: str) -> None:
        if self.cache_dir is None:
            return
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        (self.cache_dir / f"{key}.json").write_text(
            json.dumps({"model": self.settings.model, "content": content}, ensure_ascii=False),
            encoding="utf-8",
        )

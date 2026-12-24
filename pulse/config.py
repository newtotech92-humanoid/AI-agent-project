"""Loading and validation of project configuration (config/*.yaml, config/mcp.json)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_DIR = PROJECT_ROOT / "config"


class ConfigError(Exception):
    """Raised when configuration is missing or invalid."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- settings.yaml -----------------------------------------------------------


class AppSettings(_Strict):
    name: str = "Groww"
    play_package: str = "com.nextbillion.groww"
    country: str = "in"
    timezone: str = "Asia/Kolkata"


class WindowSettings(_Strict):
    weeks: int = Field(10, ge=8, le=12)
    min_reviews: int = Field(50, ge=1)
    """At least one source must supply this many in-window reviews, or ingest fails."""


class CleanSettings(_Strict):
    min_words: int = Field(8, ge=1)
    near_dedup_threshold: float = Field(0.95, ge=0.5, le=1.0)
    use_ner: bool = True
    english_only: bool = True
    strip_emojis: bool = True


class SeedTheme(_Strict):
    label: str = Field(min_length=1)
    description: str = ""
    keywords: list[str] = Field(default_factory=list)


class ThemeSettings(_Strict):
    max_themes: int = Field(5, ge=1, le=5)
    top_n: int = Field(3, ge=1)
    seeds: list[SeedTheme] = Field(default_factory=list)
    backend: Literal["auto", "tfidf", "sentence"] = "auto"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    keyword_weight: float = Field(0.6, ge=0)
    seed_anchor: float = Field(0.5, ge=0, le=1)
    refine_iters: int = Field(5, ge=0, le=50)
    min_reviews_for_refine: int = Field(30, ge=1)
    min_similarity: float = Field(0.05, ge=0, le=1)
    representatives: int = Field(10, ge=1, le=50)
    description_keywords: int = Field(4, ge=1, le=8)

    @field_validator("seeds", mode="before")
    @classmethod
    def _coerce_seeds(cls, v: Any) -> Any:
        if isinstance(v, list):
            return [{"label": s} if isinstance(s, str) else s for s in v]
        return v

    @model_validator(mode="after")
    def _top_n_within_max(self) -> ThemeSettings:
        if self.top_n > self.max_themes:
            raise ValueError(f"top_n ({self.top_n}) cannot exceed max_themes ({self.max_themes})")
        if len(self.seeds) > self.max_themes:
            raise ValueError(
                f"{len(self.seeds)} seeds exceed max_themes ({self.max_themes})"
            )
        labels = [s.label.casefold() for s in self.seeds]
        if len(set(labels)) != len(labels):
            raise ValueError("seed labels must be unique")
        return self


class RankingWeights(_Strict):
    share: float = Field(0.5, ge=0)
    negativity: float = Field(0.3, ge=0)
    growth: float = Field(0.2, ge=0)


class RankingSettings(_Strict):
    weights: RankingWeights = Field(default_factory=RankingWeights)


class QuoteSettings(_Strict):
    min_chars: int = Field(60, ge=1)
    max_chars: int = Field(250, ge=20)
    candidates: int = Field(40, ge=1)
    """How many nearest-centroid reviews per theme to consider."""

    @model_validator(mode="after")
    def _range(self) -> QuoteSettings:
        if self.min_chars > self.max_chars:
            raise ValueError("min_chars cannot exceed max_chars")
        return self


class PulseSettings(_Strict):
    max_words: int = Field(250, ge=50, le=250)
    quotes: int = Field(3, ge=1)
    actions: int = Field(3, ge=1)
    max_action_words: int = Field(25, ge=5, le=50)
    snippets_per_theme: int = Field(8, ge=5, le=12)
    quote: QuoteSettings = Field(default_factory=QuoteSettings)


class PublishSettings(_Strict):
    doc_strategy: Literal["rolling", "per_week"] = "rolling"
    doc_title: str = "Groww Weekly Review Pulse"
    doc_id_env: str = "PULSE_DOC_ID"
    """Env var holding the Google Doc ID or URL the rolling pulse is appended to."""
    recipient_env: str = "PULSE_RECIPIENT"
    email_mode: Literal["draft", "send", "off"] = "draft"
    """draft needs a `gmail.create_draft` tool; send emails PULSE_RECIPIENT immediately."""
    subject_template: str = "Groww Weekly Review Pulse — {week}"


class LLMSettings(_Strict):
    provider: str = "groq"
    base_url: str = "https://api.groq.com/openai/v1"
    api_key_env: str = "GROQ_API_KEY"
    model: str
    temperature: float = Field(0.2, ge=0, le=0.3)
    max_retries: int = Field(2, ge=0, le=5)
    """Re-asks after schema/validation failures (transport retries are separate)."""
    max_completion_tokens: int = Field(2048, ge=128)
    reasoning_effort: Literal["low", "medium", "high"] | None = "low"
    response_format: Literal["json_schema", "json_object"] = "json_schema"
    timeout_seconds: float = Field(60, gt=0)
    cache: bool = True
    price_input_per_mtok: float = Field(0.0, ge=0)
    """USD per 1M prompt tokens, used only for the cost estimate in manifest.json."""
    price_output_per_mtok: float = Field(0.0, ge=0)


class PathSettings(_Strict):
    raw_dir: Path = Path("data/raw")
    runs_dir: Path = Path("runs")
    prompts_dir: Path = Path("prompts")
    templates_dir: Path = Path("templates")


class Settings(_Strict):
    app: AppSettings = Field(default_factory=AppSettings)
    window: WindowSettings = Field(default_factory=WindowSettings)
    clean: CleanSettings = Field(default_factory=CleanSettings)
    themes: ThemeSettings = Field(default_factory=ThemeSettings)
    ranking: RankingSettings = Field(default_factory=RankingSettings)
    pulse: PulseSettings = Field(default_factory=PulseSettings)
    publish: PublishSettings = Field(default_factory=PublishSettings)
    llm: LLMSettings
    paths: PathSettings = Field(default_factory=PathSettings)


# --- sources.yaml ------------------------------------------------------------


class SourceConfig(_Strict):
    name: str
    type: Literal["play_export", "file"]
    enabled: bool = True
    path: Path
    patterns: list[str] = Field(default_factory=lambda: ["*.csv", "*.json"])
    encoding: str = "auto"
    columns: dict[str, str]
    keep_extra: list[str] = Field(default_factory=list)

    @field_validator("columns")
    @classmethod
    def _required_columns(cls, v: dict[str, str]) -> dict[str, str]:
        missing = {"text", "review_date"} - v.keys()
        if missing:
            raise ValueError(f"column mapping missing required fields: {sorted(missing)}")
        return v


class FetchConfig(_Strict):
    langs: list[str] = Field(default_factory=lambda: ["en"])
    weeks: int = Field(12, ge=1, le=26)
    max_reviews: int = Field(30000, ge=1)
    pause_seconds: float = Field(1.0, ge=0)
    out_dir: Path = Path("data/raw/play")


class SourcesConfig(_Strict):
    fetch: FetchConfig = Field(default_factory=FetchConfig)
    sources: list[SourceConfig]


# --- mcp.json / tool_map.yaml --------------------------------------------------


class MCPServerConfig(BaseModel):
    transport: Literal["stdio", "http", "sse"] = "stdio"
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    """HTTP headers; `${VAR}` placeholders are filled from the environment at connect time."""
    timeout_seconds: float = Field(90, gt=0)
    """Per-request timeout; generous because free/starter hosts cold-start slowly."""
    connect_retries: int = Field(3, ge=1, le=10)

    @model_validator(mode="after")
    def _transport_target(self) -> MCPServerConfig:
        if self.transport == "stdio" and not self.command:
            raise ValueError("stdio transport requires 'command'")
        if self.transport in ("http", "sse") and not self.url:
            raise ValueError(f"{self.transport} transport requires 'url'")
        return self


class MCPConfig(BaseModel):
    mcpServers: dict[str, MCPServerConfig]  # noqa: N815 - matches standard mcp.json key


class ToolMapping(_Strict):
    server: str
    tool: str
    args: dict[str, str] = Field(default_factory=dict)
    """Renames logical argument names to the tool's argument names."""
    defaults: dict[str, Any] = Field(default_factory=dict)
    """Fixed extra arguments always sent to the tool."""


REQUIRED_ACTIONS = ("docs.append",)
EMAIL_ACTIONS = ("gmail.create_draft", "gmail.send")


class ToolMap(_Strict):
    actions: dict[str, ToolMapping]

    @field_validator("actions")
    @classmethod
    def _required_actions(cls, v: dict[str, ToolMapping]) -> dict[str, ToolMapping]:
        missing = [a for a in REQUIRED_ACTIONS if a not in v]
        if missing:
            raise ValueError(f"tool_map missing required actions: {missing}")
        if not any(a in v for a in EMAIL_ACTIONS):
            raise ValueError(f"tool_map needs at least one of {list(EMAIL_ACTIONS)}")
        return v


# --- aggregate ---------------------------------------------------------------


class AppConfig(BaseModel):
    settings: Settings
    sources: SourcesConfig
    mcp: MCPConfig
    tool_map: ToolMap
    root: Path = PROJECT_ROOT

    @model_validator(mode="after")
    def _tool_map_servers_exist(self) -> AppConfig:
        unknown = {m.server for m in self.tool_map.actions.values()} - self.mcp.mcpServers.keys()
        if unknown:
            raise ValueError(f"tool_map references unknown MCP servers: {sorted(unknown)}")
        return self

    def resolve(self, path: Path) -> Path:
        return path if path.is_absolute() else self.root / path

    @property
    def recipient(self) -> str | None:
        return os.getenv(self.settings.publish.recipient_env) or None


def _read(path: Path) -> Any:
    if not path.exists():
        raise ConfigError(f"config file not found: {path}")
    text = path.read_text(encoding="utf-8")
    try:
        return json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)
    except (json.JSONDecodeError, yaml.YAMLError) as e:
        raise ConfigError(f"could not parse {path.name}: {e}") from e


def _format_errors(name: str, err: ValidationError) -> str:
    lines = [f"invalid {name}:"]
    for e in err.errors():
        loc = ".".join(str(p) for p in e["loc"]) or "<root>"
        lines.append(f"  - {loc}: {e['msg']}")
    return "\n".join(lines)


def load_config(config_dir: Path | None = None, root: Path | None = None) -> AppConfig:
    """Load and validate all config files. Raises ConfigError with readable messages."""
    root = root or PROJECT_ROOT
    config_dir = config_dir or root / "config"
    load_dotenv(root / ".env")

    parts: dict[str, Any] = {}
    for key, filename, model in (
        ("settings", "settings.yaml", Settings),
        ("sources", "sources.yaml", SourcesConfig),
        ("mcp", "mcp.json", MCPConfig),
        ("tool_map", "tool_map.yaml", ToolMap),
    ):
        try:
            parts[key] = model.model_validate(_read(config_dir / filename) or {})
        except ValidationError as e:
            raise ConfigError(_format_errors(filename, e)) from e

    try:
        return AppConfig(root=root, **parts)
    except ValidationError as e:
        raise ConfigError(_format_errors("configuration", e)) from e

"""CLI entry point: `python -m pulse ...`."""

from __future__ import annotations

from typing import Annotated

import typer

from pulse import __version__
from pulse.config import ConfigError, load_config
from pulse.logging_setup import setup_logging
from pulse.orchestrator import STAGE_NAMES, PipelineError, StageFailed, build_pipeline
from pulse.stages import IMPLEMENTED
from pulse.weeks import current_week, parse_week, previous_week, today_in

app = typer.Typer(help="Groww Weekly Review Pulse", no_args_is_help=True, add_completion=False)


def _validate_week(value: str | None) -> str | None:
    if value is not None:
        try:
            parse_week(value)
        except ValueError as e:
            raise typer.BadParameter(str(e)) from e
    return value


def _validate_stage(value: str | None) -> str | None:
    if value is not None and value not in STAGE_NAMES:
        raise typer.BadParameter(f"unknown stage '{value}', choose from: {', '.join(STAGE_NAMES)}")
    return value


def _load_or_exit():
    try:
        return load_config()
    except ConfigError as e:
        typer.secho(f"Configuration error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e


@app.callback()
def main(
    log_level: Annotated[str | None, typer.Option(help="DEBUG, INFO, WARNING, ERROR")] = None,
) -> None:
    setup_logging(log_level)


@app.command()
def version() -> None:
    """Print the package version."""
    typer.echo(__version__)


@app.command()
def week(
    previous: Annotated[
        bool, typer.Option("--previous", help="The last complete week instead of the current one")
    ] = False,
) -> None:
    """Print the current (or previous) ISO week in the app timezone, e.g. 2026-W51."""
    tz = _load_or_exit().settings.app.timezone
    typer.echo(previous_week(tz=tz) if previous else current_week(tz=tz))


@app.command("check-config")
def check_config() -> None:
    """Validate all files in config/."""
    cfg = _load_or_exit()
    typer.secho("Configuration OK", fg=typer.colors.GREEN)
    typer.echo(f"  app: {cfg.settings.app.name} ({cfg.settings.app.play_package})")
    typer.echo(f"  window: {cfg.settings.window.weeks} weeks")
    typer.echo(f"  themes: max {cfg.settings.themes.max_themes}, top {cfg.settings.themes.top_n}")
    typer.echo(f"  sources: {', '.join(s.name for s in cfg.sources.sources if s.enabled)}")
    typer.echo(f"  mcp servers: {', '.join(cfg.mcp.mcpServers)}")
    typer.echo(f"  recipient set: {'yes' if cfg.recipient else 'no'}")


@app.command("mcp-check")
def mcp_check() -> None:
    """Connect to each MCP server in config/mcp.json and list its tools."""
    import asyncio

    from pulse.mcp.client import MCPError, connect

    cfg = _load_or_exit()

    async def check() -> bool:
        ok = True
        mapped = {(m.server, m.tool): action for action, m in cfg.tool_map.actions.items()}
        for name, server in cfg.mcp.mcpServers.items():
            typer.echo(f"{name} ({server.transport} {server.url or server.command}) ...")
            try:
                async with connect(name, server) as session:
                    for tool in sorted(session.tools):
                        action = mapped.get((name, tool))
                        typer.echo(f"  - {tool}" + (f"  <- {action}" if action else ""))
                    for (srv, tool), action in sorted(mapped.items()):
                        if srv == name and not session.has_tool(tool):
                            typer.secho(f"  ! {action} -> {tool} is not on this server",
                                        fg=typer.colors.YELLOW)
            except MCPError as e:
                ok = False
                typer.secho(f"  failed: {e}", fg=typer.colors.RED, err=True)
        return ok

    if not asyncio.run(check()):
        raise typer.Exit(code=1)


@app.command()
def fetch(
    weeks: Annotated[int | None, typer.Option(help="How many weeks back to download")] = None,
    max_reviews: Annotated[int | None, typer.Option(help="Stop after this many reviews")] = None,
    lang: Annotated[
        list[str] | None, typer.Option(help="Review language(s), repeatable (default: config)")
    ] = None,
) -> None:
    """Download public Google Play reviews (no login) into data/raw/play/."""
    from pulse.ingest.play_fetch import default_since, fetch_play_reviews

    cfg = _load_or_exit()
    fc = cfg.sources.fetch
    app_cfg = cfg.settings.app
    since = default_since(today_in(app_cfg.timezone), weeks or fc.weeks)
    typer.echo(f"Downloading public reviews for {app_cfg.play_package} since {since} ...")
    result = fetch_play_reviews(
        package=app_cfg.play_package,
        out_dir=cfg.resolve(fc.out_dir),
        since=since,
        langs=tuple(lang or fc.langs),
        country=app_cfg.country,
        max_reviews=max_reviews or fc.max_reviews,
        pause_s=fc.pause_seconds,
    )
    typer.secho(f"Saved {result.written} reviews to {result.path}", fg=typer.colors.GREEN)
    if result.oldest and result.newest:
        typer.echo(f"  date range: {result.oldest.date()} .. {result.newest.date()}")
    if not result.reached_since:
        typer.secho(
            f"  stopped at max_reviews before reaching {since}; "
            "raise --max-reviews for full coverage",
            fg=typer.colors.YELLOW,
        )


@app.command()
def dashboard(
    port: Annotated[int, typer.Option(help="Port on 127.0.0.1")] = 8765,
) -> None:
    """Open the local dashboard: review a week and publish it (Google Doc, Gmail draft)."""
    from pulse.dashboard.server import serve

    cfg = _load_or_exit()
    typer.echo(f"Dashboard running at http://127.0.0.1:{port}/  (Ctrl+C to stop)")
    serve(cfg, port=port)


@app.command("export-dashboard")
def export_dashboard(
    week: Annotated[
        str, typer.Option(callback=_validate_week, help="ISO week to export, e.g. 2026-W51")
    ],
    out: Annotated[
        str, typer.Option(help="Snapshot folder deployed with the dashboard")
    ] = "deploy_data/runs",
) -> None:
    """Copy a validated week into deploy_data/runs/ for the Vercel dashboard."""
    from pathlib import Path

    from pulse.dashboard.export import ExportError, export_week

    cfg = _load_or_exit()
    try:
        written = export_week(cfg, week, Path(out))
    except ExportError as e:
        typer.secho(f"Export failed: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e
    typer.secho(f"Exported {week} ({len(written)} files) to {written[0].parent}",
                fg=typer.colors.GREEN)


@app.command()
def run(
    week: Annotated[
        str | None,
        typer.Option(
            callback=_validate_week, help="ISO week, e.g. 2026-W51 (default: current, IST)"
        ),
    ] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Run everything except MCP publishing")
    ] = False,
    from_stage: Annotated[
        str | None,
        typer.Option(callback=_validate_stage, help=f"Resume from stage: {', '.join(STAGE_NAMES)}"),
    ] = None,
) -> None:
    """Run the weekly pulse pipeline."""
    cfg = _load_or_exit()
    week = week or current_week(tz=cfg.settings.app.timezone)
    try:
        manifest = build_pipeline(cfg, IMPLEMENTED).run(
            week, dry_run=dry_run, from_stage=from_stage
        )
    except PipelineError as e:
        typer.secho(f"Run failed: {e}", fg=typer.colors.RED, err=True)
        # ingest keeps raw reviews in memory only, so clean can't be resumed on its own.
        if isinstance(e, StageFailed) and e.stage not in ("ingest", "clean"):
            flags = " --dry-run" if dry_run else ""
            typer.echo(f"Fix the problem, then resume with: python -m pulse run --week {week}"
                       f" --from-stage {e.stage}{flags}", err=True)
        raise typer.Exit(code=1) from e

    start, end = manifest.period
    typer.echo(f"Run {manifest.week} ({start}..{end}): {manifest.status}")
    for name, rec in manifest.stages.items():
        typer.echo(f"  {name:<9} {rec.status:<8} {rec.note or ''}".rstrip())
    s = manifest.summary
    line = f"  total     {s.get('duration_ms', 0) / 1000:.1f}s"
    if "llm_calls" in s:
        line += (f", LLM {s['llm_prompt_tokens']}+{s['llm_completion_tokens']} tokens"
                 f" (~${s['llm_cost_usd']:.4f})")
    typer.echo(line)


if __name__ == "__main__":
    app()

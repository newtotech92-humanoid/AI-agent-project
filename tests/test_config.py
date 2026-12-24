from pathlib import Path

import pytest
import yaml

from pulse.config import ConfigError, load_config


def _edit_yaml(path: Path, mutate) -> None:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    mutate(data)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def test_default_config_loads():
    cfg = load_config()
    assert cfg.settings.app.play_package == "com.nextbillion.groww"
    assert 8 <= cfg.settings.window.weeks <= 12
    assert cfg.settings.themes.max_themes <= 5
    assert cfg.settings.pulse.max_words <= 250


@pytest.mark.parametrize("weeks", [7, 13, 20])
def test_window_weeks_out_of_range(config_dir: Path, tmp_path: Path, weeks: int):
    _edit_yaml(config_dir / "settings.yaml", lambda d: d["window"].update(weeks=weeks))
    with pytest.raises(ConfigError, match="window.weeks"):
        load_config(config_dir, root=tmp_path)


def test_max_themes_above_five(config_dir: Path, tmp_path: Path):
    _edit_yaml(config_dir / "settings.yaml", lambda d: d["themes"].update(max_themes=6))
    with pytest.raises(ConfigError, match="themes.max_themes"):
        load_config(config_dir, root=tmp_path)


def test_top_n_cannot_exceed_max_themes(config_dir: Path, tmp_path: Path):
    _edit_yaml(config_dir / "settings.yaml", lambda d: d["themes"].update(max_themes=2, top_n=3))
    with pytest.raises(ConfigError, match="top_n"):
        load_config(config_dir, root=tmp_path)


def test_max_words_above_limit(config_dir: Path, tmp_path: Path):
    _edit_yaml(config_dir / "settings.yaml", lambda d: d["pulse"].update(max_words=300))
    with pytest.raises(ConfigError, match="pulse.max_words"):
        load_config(config_dir, root=tmp_path)


def test_unknown_setting_key_rejected(config_dir: Path, tmp_path: Path):
    _edit_yaml(config_dir / "settings.yaml", lambda d: d["window"].update(wekes=10))
    with pytest.raises(ConfigError, match="wekes"):
        load_config(config_dir, root=tmp_path)


def test_source_missing_text_column(config_dir: Path, tmp_path: Path):
    _edit_yaml(config_dir / "sources.yaml", lambda d: d["sources"][0]["columns"].pop("text"))
    with pytest.raises(ConfigError, match="text"):
        load_config(config_dir, root=tmp_path)


def test_tool_map_unknown_server(config_dir: Path, tmp_path: Path):
    _edit_yaml(
        config_dir / "tool_map.yaml",
        lambda d: d["actions"]["gmail.send"].update(server="outlook"),
    )
    with pytest.raises(ConfigError, match="outlook"):
        load_config(config_dir, root=tmp_path)


def test_missing_file(config_dir: Path, tmp_path: Path):
    (config_dir / "mcp.json").unlink()
    with pytest.raises(ConfigError, match="not found"):
        load_config(config_dir, root=tmp_path)

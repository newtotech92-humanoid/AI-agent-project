import shutil
from pathlib import Path

import pytest
from fakes.fake_llm import FakeLLMClient

from pulse.config import DEFAULT_CONFIG_DIR, AppConfig, load_config
from pulse.llm.gateway import LLMGateway


@pytest.fixture
def config_dir(tmp_path: Path) -> Path:
    dst = tmp_path / "config"
    shutil.copytree(DEFAULT_CONFIG_DIR, dst)
    return dst


@pytest.fixture
def tmp_cfg(config_dir: Path, tmp_path: Path) -> AppConfig:
    """Default config rooted in a temp dir, so runs/ is written there."""
    cfg = load_config(config_dir, root=tmp_path)
    for name in ("prompts", "templates"):
        shutil.copytree(DEFAULT_CONFIG_DIR.parent / name, tmp_path / name)
    return cfg


@pytest.fixture
def fake_llm() -> FakeLLMClient:
    return FakeLLMClient()


@pytest.fixture(autouse=True)
def _no_real_llm(monkeypatch, fake_llm):
    """Pipeline tests never call a real LLM: the actions stage gets a fake client."""
    monkeypatch.setattr(
        "pulse.actions.stage.make_gateway",
        lambda ctx: LLMGateway(ctx.cfg.settings.llm, None, client=fake_llm),
    )

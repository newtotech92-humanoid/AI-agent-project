"""Golden tests for LLM prompts, replayed from recorded responses (no network).

Each case in tests/golden/<prompt>/ holds:
  input.json     fixed themes and redacted snippets
  prompt.txt     the exact rendered prompt (system + user)
  response.json  a recorded model reply (see tests/golden/record.py)
  expected.json  the action ideas parsed from that reply

A prompt edit changes prompt.txt and fails here on purpose. After an intentional change,
re-record with `python tests/golden/record.py`, then refresh with UPDATE_GOLDEN=1.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest
from fakes.fake_llm import FakeLLMClient

from pulse.actions.generate import generate_actions
from pulse.config import DEFAULT_CONFIG_DIR, load_config
from pulse.llm.gateway import LLMGateway
from pulse.models import Review, Theme

GOLDEN = Path(__file__).parent / "golden"
PROMPTS = DEFAULT_CONFIG_DIR.parent / "prompts"
CASES = ["actions.v2"]
UPDATE = os.getenv("UPDATE_GOLDEN") == "1"


@dataclass
class Case:
    name: str
    week: str
    n: int
    max_words: int
    snippets_per_theme: int
    themes: list[Theme]
    reviews: dict[str, Review]
    prompt_path: Path


def load_case(name: str) -> Case:
    data = json.loads((GOLDEN / name / "input.json").read_text(encoding="utf-8"))
    reviews = [Review.model_validate(r) for r in data["reviews"]]
    return Case(
        name=name, week=data["week"], n=data["n"], max_words=data["max_words"],
        snippets_per_theme=data["snippets_per_theme"],
        themes=[Theme.model_validate(t) for t in data["themes"]],
        reviews={r.review_id: r for r in reviews},
        prompt_path=PROMPTS / f"{name}.md",
    )


def _rendered(request: dict) -> str:
    system, user = request["messages"][0]["content"], request["messages"][1]["content"]
    return f"## system\n\n{system}\n\n## user\n\n{user}\n"


def _run(case: Case, gateway: LLMGateway):
    return generate_actions(gateway, case.themes, case.reviews, prompt_path=case.prompt_path,
                            week=case.week, n=case.n, max_words=case.max_words,
                            snippets_per_theme=case.snippets_per_theme)


class _NoNetwork:
    chat = SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: pytest.fail(
        "golden replay called the model instead of using the cached response")))


@pytest.mark.parametrize("name", CASES)
def test_prompt_renders_as_recorded(name, tmp_path):
    case = load_case(name)
    recorded = json.loads((GOLDEN / name / "response.json").read_text(encoding="utf-8"))
    client = FakeLLMClient([recorded["content"]])
    llm = load_config().settings.llm
    _run(case, LLMGateway(llm, tmp_path, client=client))

    rendered = _rendered(client.requests[0])
    golden = GOLDEN / name / "prompt.txt"
    if UPDATE:
        golden.write_text(rendered, encoding="utf-8")
    assert rendered == golden.read_text(encoding="utf-8"), (
        f"{case.prompt_path.name} renders differently from tests/golden/{name}/prompt.txt. "
        "If the change is intentional, re-record (tests/golden/record.py) and rerun with "
        "UPDATE_GOLDEN=1."
    )
    assert client.requests[0]["response_format"]["type"] == llm.response_format


@pytest.mark.parametrize("name", CASES)
def test_recorded_response_replays_from_cache(name, tmp_path):
    case = load_case(name)
    recorded = json.loads((GOLDEN / name / "response.json").read_text(encoding="utf-8"))
    llm = load_config().settings.llm.model_copy(update={"model": recorded["model"]})

    # The first pass stores the recorded reply in the cache; the replay must not call a model.
    _run(case, LLMGateway(llm, tmp_path, client=FakeLLMClient([recorded["content"]])))
    replay = LLMGateway(llm, tmp_path, client=_NoNetwork())
    actions, version = _run(case, replay)

    assert version == name
    assert replay.usage.cache_hits == 1 and replay.usage.calls == 0
    got = [a.model_dump() for a in actions]
    expected_path = GOLDEN / name / "expected.json"
    if UPDATE:
        expected_path.write_text(json.dumps(got, indent=2, ensure_ascii=False) + "\n",
                                 encoding="utf-8")
    assert got == json.loads(expected_path.read_text(encoding="utf-8"))

    top_ids = {t.theme_id for t in case.themes}
    assert len(actions) == case.n
    assert {tid for a in actions for tid in a.theme_ids} == top_ids
    assert all(len(a.text.split()) <= case.max_words for a in actions)

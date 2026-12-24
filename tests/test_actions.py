import json
import shutil
from datetime import date
from pathlib import Path

import pytest
from fakes.fake_llm import FakeLLMClient, valid_actions

from pulse.actions.generate import build_input, generate_actions, load_prompt, validate_actions
from pulse.config import LLMSettings
from pulse.llm.gateway import LLMError, LLMGateway
from pulse.models import ActionIdea, Quote, Ranking, Review, Theme
from pulse.orchestrator import build_pipeline
from pulse.stages import IMPLEMENTED
from pulse.store.run_store import RunStore

PROMPT = Path(__file__).parent.parent / "prompts" / "actions.v2.md"
FIXTURE = Path(__file__).parent / "fixtures" / "synthetic_reviews.csv"
WEEK = "2026-W51"
TOP = ["T1", "T3", "T5"]


def _llm(**kw) -> LLMSettings:
    return LLMSettings(model="openai/gpt-oss-120b", **kw)


def _top_and_reviews():
    reviews = {
        f"r{i}": Review(review_id=f"r{i}", rating=1 + i % 5,
                        text_clean=f"Review number {i} about withdrawal delays and support.",
                        review_date=date(2026, 12, 15), week=WEEK)
        for i in range(12)
    }
    top = [
        Theme(theme_id=tid, label=f"Theme {tid}", description="d", size=4, share=0.3,
              avg_rating=2.0, review_ids=list(reviews)[j::3], keywords=["withdrawal"],
              representative_ids=list(reviews)[j::3][:2])
        for j, tid in enumerate(TOP)
    ]
    return top, reviews


def _good(ids=TOP):
    return {"actions": [{"text": f"Support: resolve {t} issues within 48 hours.", "theme_ids": [t]}
                        for t in ids]}


def test_validate_actions_accepts_good_output():
    out = validate_actions(_good(), TOP, 3, 25)
    assert [a.theme_ids for a in out] == [["T1"], ["T3"], ["T5"]]


@pytest.mark.parametrize("mutate,msg", [
    (lambda d: d["actions"].pop(), "exactly 3"),
    (lambda d: d["actions"][0].update(text="word " * 26), "26 words"),
    (lambda d: d["actions"][1].update(theme_ids=["T9"]), "unknown theme_ids"),
    (lambda d: d["actions"][2].update(theme_ids=[]), "at least 1 item"),
    (lambda d: d["actions"][2].update(text=d["actions"][0]["text"]), "duplicates"),
])
def test_validate_actions_rejects_bad_output(mutate, msg):
    data = _good()
    mutate(data)
    with pytest.raises(ValueError, match=msg):
        validate_actions(data, TOP, 3, 25)


def test_prompt_file_has_both_sections():
    version, system, user = load_prompt(PROMPT)
    assert version == "actions.v2"
    assert "{{ n }}" in system and "{{ themes_json }}" in user


def test_build_input_uses_representatives_and_caps_snippets():
    top, reviews = _top_and_reviews()
    data = build_input(top, reviews, snippets_per_theme=3)
    assert [d["theme_id"] for d in data] == TOP
    assert all(len(d["snippets"]) == 3 for d in data)
    first = data[0]["snippets"][0]["text"]
    assert first == reviews[top[0].representative_ids[0]].text_clean


def test_retries_with_validation_feedback_then_succeeds():
    bad = json.dumps({"actions": [{"text": "too few", "theme_ids": ["T1"]}]})
    client = FakeLLMClient([bad, valid_actions])
    gw = LLMGateway(_llm(), None, client=client)
    top, reviews = _top_and_reviews()
    actions, version = generate_actions(gw, top, reviews, prompt_path=PROMPT, week=WEEK)
    assert len(actions) == 3 and version == "actions.v2"
    assert gw.usage.calls == 2
    feedback = client.requests[1]["messages"][-1]["content"]
    assert "expected exactly 3 actions" in feedback
    req = client.requests[0]
    assert req["model"] == "openai/gpt-oss-120b"
    assert req["response_format"]["type"] == "json_schema"
    assert req["response_format"]["json_schema"]["schema"]["properties"]["actions"]["items"][
        "properties"]["theme_ids"]["items"]["enum"] == TOP
    assert req["reasoning_effort"] == "low"


def test_fails_after_max_retries():
    client = FakeLLMClient(["not json"])
    gw = LLMGateway(_llm(max_retries=2), None, client=client)
    top, reviews = _top_and_reviews()
    with pytest.raises(LLMError, match="after 3 attempts"):
        generate_actions(gw, top, reviews, prompt_path=PROMPT, week=WEEK)
    assert len(client.requests) == 3


def test_cache_avoids_second_call(tmp_path):
    client = FakeLLMClient()
    top, reviews = _top_and_reviews()
    gw1 = LLMGateway(_llm(), tmp_path, client=client)
    a1, _ = generate_actions(gw1, top, reviews, prompt_path=PROMPT, week=WEEK)
    gw2 = LLMGateway(_llm(), tmp_path, client=client)
    a2, _ = generate_actions(gw2, top, reviews, prompt_path=PROMPT, week=WEEK)
    assert a1 == a2
    assert len(client.requests) == 1
    assert gw2.usage.cache_hits == 1 and gw2.usage.calls == 0


def test_missing_api_key_is_a_clear_error(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    gw = LLMGateway(_llm(), None)
    with pytest.raises(LLMError, match="GROQ_API_KEY is not set"):
        _ = gw.client


def test_pipeline_rank_and_actions_end_to_end(tmp_cfg, fake_llm):
    play = tmp_cfg.root / "data" / "raw" / "play"
    play.mkdir(parents=True)
    shutil.copy(FIXTURE, play / "com.nextbillion.groww_public_20261220.csv")
    tmp_cfg.settings.themes.backend = "tfidf"

    manifest = build_pipeline(tmp_cfg, IMPLEMENTED).run(WEEK, dry_run=True)
    assert manifest.stages["rank"].status == "ok"
    assert manifest.stages["actions"].status == "ok"

    store = RunStore(tmp_cfg.root / "runs", WEEK)
    ranking = store.load("ranking.json", Ranking)
    quotes = store.load_list("quotes.json", Quote)
    actions = store.load_list("actions.json", ActionIdea)
    reviews = {r.review_id: r for r in store.load_list("reviews.clean.jsonl", Review)}

    assert len(ranking.top_theme_ids) == 3
    assert all(t.label != "Other" for t in ranking.themes if t.theme_id in ranking.top_theme_ids)
    assert [t.score for t in ranking.themes] == sorted((t.score for t in ranking.themes),
                                                      reverse=True)
    assert len(quotes) == 3
    assert [q.theme_id for q in quotes] == ranking.top_theme_ids
    assert all(q.text in reviews[q.review_id].text_clean for q in quotes)
    assert len(actions) == 3
    assert all(set(a.theme_ids) <= set(ranking.top_theme_ids) for a in actions)
    assert all(len(a.text.split()) <= 25 for a in actions)
    assert manifest.stages["actions"].counts["llm.calls"] == 1

    snippets = fake_llm.requests[0]["messages"][1]["content"]
    assert "@example.com" not in snippets

    resumed = build_pipeline(tmp_cfg, IMPLEMENTED).run(WEEK, dry_run=True, from_stage="actions")
    assert resumed.stages["rank"].status == "reused"
    assert resumed.stages["actions"].status == "ok"

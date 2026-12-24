"""Re-record golden LLM responses after an intentional prompt change.

Run: python tests/golden/record.py            (needs GROQ_API_KEY in .env, makes one real call)
Then: UPDATE_GOLDEN=1 pytest tests/test_golden_prompts.py   (refreshes prompt.txt/expected.json)
Review the diffs before committing.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

GOLDEN = Path(__file__).resolve().parent
sys.path.insert(0, str(GOLDEN.parent))

from test_golden_prompts import CASES, load_case  # noqa: E402

from pulse.actions.generate import generate_actions  # noqa: E402
from pulse.config import load_config  # noqa: E402
from pulse.llm.gateway import LLMGateway  # noqa: E402


class _Recorder:
    """Wraps the real OpenAI client and keeps the raw content of the accepted reply."""

    def __init__(self, gateway: LLMGateway):
        self.gateway = gateway
        self.content: str | None = None
        original = gateway._call

        def call(*args, **kwargs):
            self.content = original(*args, **kwargs)
            return self.content

        gateway._call = call  # type: ignore[method-assign]


def main() -> None:
    cfg = load_config()
    for name in CASES:
        case = load_case(name)
        with tempfile.TemporaryDirectory() as tmp:
            settings = cfg.settings.llm.model_copy(update={"cache": False})
            gateway = LLMGateway(settings, Path(tmp))
            recorder = _Recorder(gateway)
            generate_actions(gateway, case.themes, case.reviews, prompt_path=case.prompt_path,
                             week=case.week, n=case.n, max_words=case.max_words,
                             snippets_per_theme=case.snippets_per_theme)
        (GOLDEN / name / "response.json").write_text(
            json.dumps({"model": settings.model, "content": recorder.content},
                       indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(f"recorded {name} with {settings.model}")


if __name__ == "__main__":
    main()

# Groww Weekly Review Pulse

Turns public Google Play reviews of Groww into a one-page weekly pulse: up to 5 themes (top 3
shown), 3 verbatim anonymous quotes, and 3 action ideas, in 250 words or fewer. The pulse is
appended to a Google Doc and sent as a Gmail draft through a hosted Google Workspace MCP server.
A read-only dashboard shows each week on Vercel.

- Live dashboard: https://ai-agent-project-mauve.vercel.app/
- Design docs: [problem statement](docs/problemStatement.md), [architecture](docs/architecture.md),
  [implementation plan](docs/implementation-plan.md), [Vercel runbook](docs/deployment.md)

```
fetch ─▶ ingest ─▶ clean (PII scrub) ─▶ themes ─▶ rank + quotes ─▶ actions (LLM) ─▶ compose ─▶ validate ─▶ publish (MCP)
```

Each run writes `runs/<week>/` (redacted artifacts plus `manifest.json`). Only the actions stage
calls an LLM; themes are built locally. There is no Google OAuth or REST code in this repo: all
Google access goes through the MCP server.

---

## 1. Setup (about 10 minutes)

Needs Python 3.11+ and git.

```powershell
git clone https://github.com/newtotech92-humanoid/AI-agent-project.git
cd AI-agent-project
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # macOS/Linux: source .venv/bin/activate
pip install -e ".[dev,llm]"
copy .env.example .env                 # macOS/Linux: cp .env.example .env
python -m pulse check-config
```

Optional: `pip install -e ".[ml]"` adds sentence-transformers embeddings and spaCy name
detection. Without it, themes use TF-IDF and PII scrubbing uses regex patterns (this is what CI
and the scheduled job use).

### Environment variables (`.env`)

| Variable | Needed for | Where to get it |
| --- | --- | --- |
| `GROQ_API_KEY` | Action ideas (every run) | https://console.groq.com/keys |
| `MCP_API_KEY` | Publishing | Render dashboard of the MCP server, under Environment |
| `PULSE_DOC_ID` | Publishing | URL or ID of a Google Doc you create once by hand |
| `PULSE_RECIPIENT` | Publishing | Address that receives the Gmail draft |
| `LOG_LEVEL` | Optional | `DEBUG`, `INFO`, `WARNING`, or `ERROR` |

`.env` is git-ignored and must never be committed.

### MCP server

`config/mcp.json` points at the hosted server
(`https://google-workspace-mcp-1hcm.onrender.com/mcp`) and sends `Bearer ${MCP_API_KEY}`, filled
from the environment at connect time. `config/tool_map.yaml` maps the pipeline's actions to the
server's tools. Check the connection with:

```powershell
python -m pulse mcp-check
```

It lists the server's tools and flags any mapped tool the server lacks. The free Render instance
sleeps when idle, so the first call can take up to a minute; the client retries 3 times.

---

## 2. Get Play Store reviews

```powershell
python -m pulse fetch
```

Downloads the public review listing (no login) for the last 12 weeks into `data/raw/play/`.
Reviewer names, avatars, and developer replies are never saved. Alternatively, drop Play Console
review exports (`reviews_reviews_*.csv`) into the same folder. Both are configured in
`config/sources.yaml`. `data/raw/` is git-ignored.

---

## 3. Run the pipeline

```powershell
python -m pulse run --week 2026-W51 --dry-run   # everything except publishing
python -m pulse run --week 2026-W51             # also appends to the Doc and creates the draft
python -m pulse week --previous                 # prints the last complete ISO week
```

Without `--week`, the current ISO week in IST is used. The weekly job reports on the previous
(complete) week.

Outputs in `runs/<week>/`: `pulse.md` (the note), `pulse.json`, `themes.json`, `ranking.json`,
`quotes.json`, `actions.json`, `validation.json`, `publish.json`, and `manifest.json`. The manifest
records each stage's status, duration and counts, plus a run `summary` (reviews, themes, words,
LLM calls, tokens, and an estimated cost from `llm.price_*_per_mtok` in `config/settings.yaml`).

If a stage fails, the CLI prints the command to resume, for example
`python -m pulse run --week 2026-W51 --from-stage actions`. Earlier outputs are reused.

Publishing is idempotent: `publish.json` records each step, and a step marked done is never
repeated, so re-running a week never appends the doc section twice or creates a second draft.

### Dashboard

```powershell
python -m pulse dashboard                                # http://127.0.0.1:8765/
python -m pulse export-dashboard --week 2026-W51         # snapshot for Vercel (deploy_data/)
```

The local dashboard has "Save to Google Doc" and "Create Gmail draft" buttons. The Vercel
deployment runs read-only (no `MCP_API_KEY` there), so nobody can publish from the public URL.
See [docs/deployment.md](docs/deployment.md).

---

## 4. Weekly schedule (GitHub Actions)

`.github/workflows/weekly-pulse.yml` runs every **Monday at 09:00 IST**. It downloads reviews,
runs the pipeline for last week, publishes to the Google Doc and Gmail draft, and commits the
dashboard snapshot to `deploy_data/`. That commit triggers a Vercel redeploy. Nothing runs on
your computer.

One-time setup: in GitHub, open **Settings > Secrets and variables > Actions** and add these
repository secrets: `GROQ_API_KEY`, `MCP_API_KEY`, `PULSE_DOC_ID`, `PULSE_RECIPIENT`.

- **Run it now:** Actions > Weekly pulse > Run workflow. You can pick a week and tick "Dry run"
  to build the pulse without publishing.
- **Results:** each run shows a summary (stage table and the pulse) and keeps `manifest.json`,
  `pulse.md` and `validation.json` as an artifact for 30 days. A failed run sends GitHub's
  failure email to the repository owner.
- **State between runs:** `runs/` is kept in the repository's private Actions cache (never
  committed). If the cache has expired, publish state is recovered from `deploy_data/`, so a
  re-run still won't publish a week twice.

`.github/workflows/ci.yml` runs lint and all tests on every push and pull request, including a
full dry run on the 500-review synthetic fixture. No secrets are needed for CI.

---

## 5. Tests

```powershell
pytest -q
ruff check .
```

- `tests/test_integration.py`: end-to-end CLI dry run on `tests/fixtures/synthetic_reviews.csv`.
- `tests/test_golden_prompts.py`: replays a recorded LLM response for `prompts/actions.v2.md`.
  If you change the prompt on purpose, re-record and refresh the golden files, then review the
  diff:

  ```powershell
  python tests/golden/record.py      # one real LLM call (needs GROQ_API_KEY)
  $env:UPDATE_GOLDEN="1"; pytest tests/test_golden_prompts.py; Remove-Item Env:UPDATE_GOLDEN
  ```

- `tests/test_security.py`: secrets and raw data stay git-ignored, workflows use least privilege.
- Tests never call a real LLM or MCP server (a fake MCP server and a fake LLM client are used).

---

## 6. Troubleshooting

| Symptom | Fix |
| --- | --- |
| `no reviews found` or `too few reviews` | Run `python -m pulse fetch`. The largest source needs at least `window.min_reviews` (50) reviews in the window. |
| `all N reviews were filtered out` | Check the source files; the counts show which filter dropped them (`clean.min_words`, `clean.english_only`). |
| `GROQ_API_KEY is not set` | Add it to `.env` (locally) or to the repository secrets (Actions). |
| `model output failed validation after 3 attempts` | Usually transient. Resume with `--from-stage actions`. |
| `mcp-check` fails or times out | The Render server may be asleep: open its URL, wait a minute, retry. Check `MCP_API_KEY`. |
| `PartiallyPublished` (doc done, email failed) | Re-run the same week: only the email step is retried. |
| `validation.json did not pass` | Read `validation.json`: word count, PII, or quote checks failed. Nothing is published. |
| Scheduled run fails at "Check secrets" | Add the listed repository secrets (section 4). |
| Dashboard shows an old week | Check that the weekly run's "Update dashboard snapshot" step pushed a commit, and that Vercel redeployed. |

---

## 7. Security

- No credentials in code. Secrets come from `.env` locally and from repository secrets in
  Actions. `config/mcp.json` only holds a `${MCP_API_KEY}` placeholder.
- `.env`, `data/raw/`, `runs/` and `.vercel/` are git-ignored (enforced by `tests/test_security.py`).
- PII is redacted before storage and before the LLM call, and a final check blocks publishing if
  any PII remains. The dashboard snapshot contains no recipient address.
- The MCP server holds the Google credentials. Keep its refresh token to the narrowest scopes:
  Docs append on the target document and `gmail.compose` for drafts (no send scope while
  `email_mode` is `draft`). Keep `ENABLE_DRIVE_SEARCH` off.
- Workflows declare least-privilege permissions (`contents: read` for CI, `contents: write` only
  for the weekly snapshot commit).

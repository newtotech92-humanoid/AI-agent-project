# Implementation Plan — Groww Weekly Review Pulse

> Related docs: [`problemStatement.md`](./problemStatement.md) · [`architecture.md`](./architecture.md)
>
> Scope: **Google Play Store reviews only** (Apple App Store deferred).

## Overview

The project is built in **8 phases**. Each phase ends in something you can run and check, so the pipeline grows one stage at a time. The pipeline works end to end as a **dry run** (local `pulse.md`) by Phase 6. Publishing through MCP comes in Phase 7.

| Phase | Name | Key output | Est. effort |
| --- | --- | --- | --- |
| 0 | Project setup | Repo skeleton, config, CLI stub | 0.5 day |
| 1 | Data models & run store | Pydantic models, `runs/<week>/` persistence | 0.5 day |
| 2 | Ingestion | Play Store export adapter → `RawReview` | 1 day |
| 3 | Cleaning & PII scrubbing | Redacted, deduplicated, windowed `Review`s | 1.5 days |
| 4 | Theme engine | ≤ 5 labeled themes + assignments | 2 days |
| 5 | Ranking, quotes & actions | Top 3 themes, 3 verbatim quotes, 3 action ideas | 1.5 days |
| 6 | Composition & validation | ≤ 250-word `pulse.md` + validators (dry run) | 1 day |
| 7 | MCP publishing | Google Doc + Gmail draft via MCP | 1.5 days |
| 8 | Hardening, scheduling & docs | Weekly schedule, tests, README | 1 day |

**Total:** about 10–11 working days for one developer.

```mermaid
gantt
    dateFormat  YYYY-MM-DD
    title Groww Review Pulse — Phase Timeline
    section Foundation
    P0 Setup                 :p0, 2026-12-21, 1d
    P1 Models & Store        :p1, after p0, 1d
    section Data
    P2 Ingestion             :p2, after p1, 1d
    P3 Cleaning & PII        :p3, after p2, 2d
    section Intelligence
    P4 Theme Engine          :p4, after p3, 2d
    P5 Rank/Quotes/Actions   :p5, after p4, 2d
    P6 Compose & Validate    :p6, after p5, 1d
    section Delivery
    P7 MCP Publishing        :p7, after p6, 2d
    P8 Hardening & Schedule  :p8, after p7, 1d
```

---

## Phase 0 — Project Setup

**Goal:** a clean Python project that you can run and that is ready for development.

**Tasks**
- [x] Set up `pyproject.toml` (Python 3.11+) with dependencies: `pydantic`, `typer`, `pyyaml`, `python-dotenv`, `jinja2`, `pandas`, `scikit-learn`, `mcp`. Optional extras: `[ml]` (`sentence-transformers`, `spacy`), `[llm]` (LLM SDK), `[dev]` (`pytest`, `hypothesis`, `ruff`).
- [x] Create the folder layout from [architecture §6](./architecture.md#6-repository-layout): `pulse/`, `config/`, `prompts/`, `templates/`, `tests/`, `data/raw/`, `runs/`.
- [x] Add a `.gitignore` covering `data/raw/`, `runs/`, `.env`, `.venv/`, and caches.
- [x] Add a `.env.example` with `GROQ_API_KEY` and `PULSE_RECIPIENT`.
- [x] Write starter versions of `config/settings.yaml`, `config/sources.yaml`, `config/mcp.json`, and `config/tool_map.yaml`.
- [x] Add a config loader (`pulse/config.py`) that validates settings, including `window.weeks ∈ [8, 12]` and `max_themes ≤ 5`.
- [x] Add a CLI stub: `python -m pulse run --week <ISO> [--dry-run] [--from-stage <name>]`.
- [x] Set up structured JSON logging.

**Outputs:** a project skeleton, and `python -m pulse --help` works.

**Exit criteria**
- `pip install -e .[dev]` succeeds on Windows.
- `ruff` and `pytest` run cleanly (with placeholder tests).
- Invalid config values (for example `weeks: 20`) fail with a clear error.

---

## Phase 1 — Data Models & Run Store

**Goal:** typed contracts between stages, and saved output for every run.

**Tasks**
- [x] Write `pulse/models.py`: `RawReview`, `Review`, `Theme`, `Quote`, `ActionIdea`, `Pulse` (per [architecture §5](./architecture.md#5-data-models-pydantic)).
- [x] Write `pulse/store/run_store.py`:
  - `RunStore(week)` creates `runs/<week>/`.
  - `save(stage, obj)` and `load(stage)` for JSONL/JSON files.
  - `manifest.json` records the config hash, versions, stage status, and timings.
- [x] Add ISO week helpers: `current_week()` and `week_range(week) -> (start, end)` in IST.
- [x] Add an orchestrator skeleton (`pulse/orchestrator.py`) with stage registration, ordered execution, and `--from-stage` resume using saved outputs.

**Outputs:** models, run store, and an orchestrator that runs no-op stages.

**Exit criteria**
- Unit tests show that models round-trip through save and load correctly.
- `python -m pulse run --dry-run` creates `runs/<week>/manifest.json` with every stage marked `skipped` or `ok`.

---

## Phase 2 — Ingestion (Google Play Store)

**Goal:** load public Play Store review exports into `RawReview` objects.

**Tasks**
- [x] Define the `ReviewSource` protocol (`pulse/ingest/base.py`).
- [x] Write `PlayStoreExportSource` (`pulse/ingest/play_export.py`):
  - Reads CSV/JSON files from `data/raw/play/`.
  - Maps columns using `config/sources.yaml` (for example `Star Rating → rating`, `Review Text → text`, `Review Last Update Date → review_date`).
  - Handles encodings (UTF-8 and UTF-16 for Play Console CSVs) and messy rows.
- [x] Write `FileSource` (`pulse/ingest/file_source.py`), a generic CSV/JSON reader driven by a column mapping.
- [x] Add an ingestion stage to the orchestrator that writes `reviews.raw.jsonl` **to memory or a temp location only**. Raw text is never saved to `runs/`.
- [x] Obtain or prepare a **public sample export** of Groww reviews for development, and a **synthetic fixture** (~500 reviews) for tests.
  - `python -m pulse fetch` downloads the public, no-login Play Store review listing (`pulse/ingest/play_fetch.py`) into `data/raw/play/`, dropping reviewer names, avatars, and replies.
  - `tests/fixtures/synthetic_reviews.csv` (generated by `tests/fixtures/make_synthetic.py`): 500 reviews with planted PII, duplicates, and malformed rows.

**Outputs:** a list of `RawReview` objects from Play Store exports.

**Exit criteria**
- Ingestion of the sample export logs the count and date range.
- Bad rows are skipped and counted, without crashing.
- No source in the code needs a login or session cookie (ToS compliance).

---

## Phase 3 — Cleaning, PII Scrubbing & Filtering

**Goal:** turn raw reviews into **redacted, normalized, deduplicated** reviews within the 8–12 week window.

**Tasks**
- [x] **Normalizer** (`pulse/clean/normalize.py`): NFC Unicode, whitespace trim, date parsing to UTC, ratings clamped to 1–5, language detection, `review_id = sha1(...)`, and the ISO `week` field.
- [x] **PII scrubber** (`pulse/clean/pii.py`):
  - Drop identity fields: reviewer name, user ID, avatar, device, reply author.
  - Regex redaction: emails, phone numbers (Indian and international), PAN, 12-digit Aadhaar-like numbers, UPI IDs, account numbers and IFSC codes, order and transaction IDs, URLs containing tokens.
  - spaCy NER `PERSON` names → `[name]` (with regex self-intro name fallback).
  - Record a `pii_redactions` count for each review.
- [x] **Filter** (`pulse/clean/filter.py`):
  - Time window: `[run_date − N weeks, run_date]`.
  - Exact dedup on `(store, normalized_text)`, plus near-dedup (TF-IDF cosine similarity > 0.95).
  - Remove emojis from review text during normalization (emoji-only reviews become empty and are discarded).
  - Discard reviews with fewer than 8 words (`min_words: 8`).
  - Discard all non-English reviews (`english_only: true`).
- [x] Save `reviews.clean.jsonl` and summary stats (counts, rating distribution, weekly volume) to the manifest.

**Outputs:** `runs/<week>/reviews.clean.jsonl`.

**Exit criteria**
- `tests/test_pii.py`: every PII value planted in the fixtures is redacted, and normal text is mostly untouched (precision checked by eye on a sample).
- No raw identity field appears anywhere in `runs/`.
- Window and dedup tests pass, including edge dates at the window boundaries.

---

## Phase 4 — Theme Engine

**Goal:** group reviews into **at most 5** clearly labeled, Groww-relevant themes grounded in the actual review distribution.

**Data-grounded theme strategy (from `runs/2026-W51/reviews.clean.jsonl`, 1,298 clean reviews):**
- The clean dataset is sharply bimodal: **51.7% low-rated (1–3★, 671 reviews)** and **48.3% high-rated (4–5★, 627 reviews)**.
- Naive unsupervised clustering risks letting generic 4–5★ praise ("great UI, easy for beginners") absorb multiple clusters while merging distinct pain points (trading glitches, support, KYC, payments/charges).
- Use a **5-theme Groww seed taxonomy** aligned with the observed signal in the clean reviews:
  1. **Trading, Orders & App Stability** (F&O, intraday, charts, lag/crashes, order execution — ~398 mentions, 242 low-rated)
  2. **Payments, Withdrawals & Charges** (UPI/mandates, fund settlements, brokerage/DP/hidden fees — ~174 payment/withdrawal + ~138 charge mentions)
  3. **Customer Support & Resolution** (tickets, response delays, chat/phone support — ~241 mentions, 190 low-rated)
  4. **Account, KYC & Login** (onboarding, verification, OTP, account blocking/closure — ~178 mentions, 140 low-rated)
  5. **Investing Experience & UI (MF/SIP/IPO)** (mutual funds, SIP, IPO, beginner-friendly UI — ~447 mentions, mostly 4–5★)
- **No LLM (zero tokens):** theming is fully local and deterministic. Reviews are scored against the seed themes (keyword hits + vector similarity), refined with seed-anchored k-means, labeled with the configured seed labels, and described with this week's top c-TF-IDF keyphrases.

**Tasks**
- [x] **Seed taxonomy in config** (`config/settings.yaml` → `themes.seeds`): each seed has a `label`, a `description`, and a `keywords` list. Validation: seeds ≤ `max_themes`, unique labels; plain string seeds are still accepted.
- [x] **Embeddings** (`pulse/themes/embed.py`): `backend: auto | tfidf | sentence`. Default is TF-IDF (1–2 grams, core `scikit-learn` only). `auto` uses local `sentence-transformers` when the `[ml]` extra is installed, with embeddings cached per `review_id` in `runs/.cache/embeddings/`. PII placeholders like `[txn_id]` are ignored.
- [x] **Seed-guided assignment** (`pulse/themes/cluster.py`):
  - Score = cosine(review, centroid) + `keyword_weight` × saturating seed-keyword hits.
  - Centroids start at the seed prototypes and are refined k-means style (`refine_iters`), blended with the seed (`seed_anchor`) so generic 4–5★ praise can't drift and swallow pain-point themes.
  - Weak-signal reviews keep their nearest centroid; reviews with zero overlap go to the theme with the closest average rating. If there are fewer seeds than `max_themes`, weak-signal reviews go to an `Other` bucket instead.
  - No seeds configured → plain KMeans (`k ≤ max_themes`, fixed random state).
- [x] **Labeling** (`pulse/themes/label.py`, no LLM):
  - Label = seed label (stable across weeks, which keeps week-over-week growth clean).
  - Description (≤ 20 words) = top c-TF-IDF keyphrases for the theme this week plus a sentiment phrase, e.g. *"Users mention customer support, response and customer care; mostly negative feedback."*
  - `representative_ids`: up to `representatives` reviews nearest the centroid, **rating-stratified** across 1–3★ and 4–5★ (input for Phase 5 quotes/actions).
- [x] **Fallback:** below `min_reviews_for_refine` (30) reviews, skip refinement and assign by seed similarity only (still capped at 5).
- [x] Save `themes.json` with review assignments (ordered nearest-centroid first), sizes, shares, average ratings, keywords, and representatives.

**Outputs:** `runs/<week>/themes.json`.

**Result on `2026-W51` (1,298 reviews, TF-IDF backend, ~0.4 s):** Investing Experience & UI 544 (4.2★), Trading/Orders/Stability 303, Payments/Withdrawals/Charges 185, Customer Support 159 (1.9★), Account/KYC/Login 107.

**Exit criteria**
- `tests/test_themes_limit.py`: the theme count is never more than 5, on both large and tiny inputs.
- Every clean review is assigned to exactly one theme.
- A manual spot check finds the labels meaningful on the real Groww sample.

---

## Phase 5 — Ranking, Quote Selection & Action Ideas

**Goal:** pick the **top 3 themes**, **3 verbatim quotes**, and **3 grounded action ideas**.

**LLM:** Groq (OpenAI-compatible API at `https://api.groq.com/openai/v1`), model `openai/gpt-oss-120b`, called through the `openai` SDK (`[llm]` extra). The key comes from `GROQ_API_KEY` in `.env`. Only the action generator uses the LLM: one call per run, or zero when cached.

**Tasks**
- [x] **Ranker** (`pulse/rank/score.py`): `score = w1·share + w2·(1 − avg_rating/5) + w3·wow_growth`, with weights from config. Week-over-week growth = change in share versus the latest earlier `runs/<week>/themes.json`, matched by theme label (0 when there is no previous run). Ties break by size. Exclude `Other` from the top 3.
- [x] **Quote selector** (`pulse/rank/quotes.py`):
  - Rank the 40 nearest-centroid candidates per top theme by closeness, length (60–250 characters), whether the rating matches the theme's sentiment, and theme keywords. Penalize PII placeholders and ALL-CAPS text.
  - Sentence-level snippet extraction: the best run of whole sentences within 250 characters, sliced straight from `text_clean`, so it is always a **contiguous substring**.
  - Check verbatim with `snippet in review.text_clean`. If it fails, fall back to the next candidate. If a theme has no valid quote, the next-ranked theme takes its place.
  - Keep only `review_id`, `rating`, and `store` with each quote.
- [x] **LLM gateway** (`pulse/llm/gateway.py`): structured output (`json_schema`, strict, with `theme_ids` limited to the top 3 by an enum), temperature 0.2, `reasoning_effort: low`, re-asks with validation feedback, and a response cache in `runs/.cache/llm/` keyed by `(prompt_version, model, input_hash)`. Token usage is recorded in the manifest.
- [x] **Action generator** (`pulse/actions/generate.py` + `prompts/actions.v2.md`):
  - Input: the top 3 themes (label, description, size, share, rating, keywords) plus 8 rating-stratified redacted snippets each.
  - Output: exactly 3 `ActionIdea`s, each ≤ 25 words, each linked to at least one top `theme_id`, with no duplicates.
  - Pydantic validation with up to 2 retries.
- [x] Save `ranking.json`, `quotes.json`, and `actions.json`.

**Outputs:** `runs/<week>/ranking.json`, `runs/<week>/quotes.json`, and `runs/<week>/actions.json`.

**Exit criteria**
- `tests/test_quotes_verbatim.py` (property-based): every selected quote is a substring of its source review.
- Always exactly 3 quotes and 3 actions. Every action's `theme_ids` refers to the top 3.
- The scoring math is unit-tested with hand-calculated examples.

---

## Phase 6 — Pulse Composition & Validation (Dry Run Complete)

**Goal:** render the one-page note and block anything that breaks the rules.

**Tasks**
- [x] **Template** (`templates/pulse.md.j2`) using the fixed structure from [architecture §4.8](./architecture.md#48-pulse-composer-pulsecompose): header (week, date range, review count, 10-week window, average rating with Δ versus the previous run), Top Themes, What Users Said, Action Ideas (each tagged with its theme number).
- [x] **Composer** (`pulse/compose/render.py`): render, count words (body only: excludes the title line, list markers, and symbol-only tokens), and shorten if over 250 words: theme descriptions first (15 → 12 → 10 → 8 → 6 words → dropped), then actions (20 → 16 → 12 → 10 words). **Never edit quotes.** If quotes alone break the budget, the over-length pulse is saved and `LengthValidator` blocks it.
- [x] **Validators** (`pulse/validate/validators.py`):
  - `ThemeCountValidator` (≤ 5 total, exactly 3 shown, all rendered, never `Other`)
  - `QuoteVerbatimValidator` (exactly 3 quotes, each an exact substring of its source review, rendered verbatim, rating matches the source)
  - `ActionValidator` (exactly 3 ideas, ≤ 25 words, referencing only shown themes, all rendered)
  - `LengthValidator` (≤ 250 words, recounted from the final Markdown)
  - `PiiValidator` (re-scans the final text with the Phase 3 PII patterns)
- [x] Save `pulse.md`, `pulse.json` (structured, for Phase 7), and `validation.json`. Any failure stops the run before publishing.

**Outputs:** `runs/<week>/pulse.md`, `runs/<week>/pulse.json`, and `runs/<week>/validation.json`.

**Result on `2026-W51`:** full dry run passes from start to finish. The pulse is 229/250 words, all 5 validators pass, and Groq is called once (about 2,100 tokens; zero tokens on re-runs thanks to the cache).

> Note: the first real validation run caught a Phase 3 bug. The transaction-ID PII pattern matched "order" followed by any 6+ letter word (e.g. "order execution"), over-redacting normal text. IDs now need at least one digit.

**Exit criteria**
- `python -m pulse run --dry-run` produces a valid pulse from the real Groww sample from start to finish.
- `tests/test_length.py` and validator tests pass, including deliberately broken inputs (a fake quote, planted PII, a 300-word body).
- **Milestone:** a reviewer can read `pulse.md` in under 2 minutes, and it meets every deliverable in the problem statement.

---

## Phase 7 — MCP Publishing (Google Docs + Gmail)

**Goal:** publish the pulse to Google Docs and create a Gmail draft **using only the deployed Google Workspace MCP server**.

**MCP server:**
- **Hosted URL:** `https://google-workspace-mcp-1hcm.onrender.com` (Streamable HTTP endpoint: `POST /mcp`, stateless)
- **Source repo:** `https://github.com/newtotech92-humanoid/mcp-server.git`
- **Auth:** every request needs `Authorization: Bearer <MCP_API_KEY>` (the server's key, from the Render dashboard). Google OAuth is handled inside the server, so there are no Google credentials in this repo.
- **Tools it actually exposes** (from its source):
  - `append_to_google_doc(document_id, content, add_newline)`: appends **plain text** to an **existing** doc. There is no create or update tool.
  - `send_gmail(to, subject, body, cc, bcc, is_html)`: **sends** immediately.
  - `create_gmail_draft(to, subject, body, cc, bcc, is_html)`: saves a draft **without sending**. Needs the `gmail.compose` scope on the server's refresh token.
  - `search_google_docs(query, max_results)`: only when the server runs with `ENABLE_DRIVE_SEARCH=true` (off on Render).

**What this means for the pipeline:**
- The Google Doc is created **once by hand**, and its URL/ID goes in `.env` as `PULSE_DOC_ID`. If drive search is enabled on the server, the doc can also be found by title.
- Doc strategy is `rolling` only: each week's section is appended to the end (oldest first). `per_week` is rejected with a clear error.
- The doc is append-only, so "update instead of duplicate" becomes "never append the same week twice" (tracked in `publish.json`).
- Email: `publish.email_mode` is `draft` (default: `gmail.create_draft → create_gmail_draft`), `send` (emails `PULSE_RECIPIENT` immediately, once per week), or `off`.

**Tasks**
- [x] **Configure the MCP server** in `config/mcp.json`: `transport: http`, `url: .../mcp`, `headers: {Authorization: "Bearer ${MCP_API_KEY}"}` (filled from `.env` at connect time), 90 s timeout. `python -m pulse mcp-check` connects, lists tools, and flags mapped tools the server lacks.
- [x] **MCP client** (`pulse/mcp/client.py`): Streamable HTTP or stdio via the `mcp` Python SDK. `initialize` + `list_tools` at startup, retried 3× with exponential backoff (covers Render cold starts). Tool calls that write (`append`, `send`) are **never auto-retried**, so a timeout can't create a duplicate.
- [x] **Tool mapping** (`pulse/mcp/tool_map.py` + `config/tool_map.yaml`): `docs.append → append_to_google_doc`, `docs.find → search_google_docs`, `gmail.send → send_gmail`, and an optional `gmail.create_draft`. Supports argument renames (`args`) and fixed extras (`defaults`). Requires `docs.append` plus at least one email action.
- [x] **Publisher** (`pulse/mcp/publish.py` + `pulse/mcp/stage.py`):
  - Refuses to run unless `validation.json` passed.
  - Converts Markdown to plain text for Docs/email in `pulse/compose/docs_format.py` (headings → UPPERCASE, bullets → •, quotes unchanged), with a separator line between weeks.
  - Email: to `PULSE_RECIPIENT`, subject `Groww Weekly Review Pulse — <week>`, body = the pulse plus the doc link.
  - Idempotency: `publish.json` stores `doc_id`, `doc_url`, `message_id`/`thread_id`/`draft_id`, the content hash, and per-step status. A step marked `done` is never repeated. The recipient is stored masked.
  - Partial failure: doc done + email failed → `PartiallyPublished`, and a re-run retries only the email. If the doc fails, no email is sent.
- [x] **Fake MCP server** for tests (`tests/fakes/fake_mcp_server.py`): a real stdio MCP server built on the SDK, mirroring the hosted tool names. It records calls and can inject failures or optionally expose draft/search tools. The HTTP path was also smoke-tested locally against the same fake.

**Outputs:** the weekly section appended to the rolling Google Doc, an email (draft or sent, per `email_mode`) linking to it, and `runs/<week>/publish.json`.

**Exit criteria**
- [x] `tests/test_mcp_publish.py` passes against the fake server (create, re-run without duplicates, partial-failure retry, draft/send/off modes, doc lookup, connect retries).
- [x] A real run against `https://google-workspace-mcp-1hcm.onrender.com` appends the doc section and creates the Gmail draft (`2026-W51`). Running it again does **not** duplicate either.
- [x] A code search confirms there are no Google SDK imports and no OAuth or REST code in `pulse/` (enforced by a test).

---

## Phase 7.5 — Local Dashboard (Stitch design)

**Goal:** review a week's pulse in a browser and publish it with two buttons, following the Stitch design in `stitch_groww_review_pulse_dashboard/`.

**Run:** `python -m pulse dashboard` (optional `--port`, default 8765), then open `http://127.0.0.1:8765/`.

**Tasks**
- [x] **Data layer** (`pulse/dashboard/service.py`): reads `runs/<week>/` (pulse, ranking, quotes, actions, validation, publish) and builds the page view: summary metrics, top-3 theme cards, all-themes table, quotes, action ideas, and publish status.
- [x] **Publish buttons:** "Save to Google Doc" runs only the doc step, and "Create Gmail draft" runs only the draft step (needs the doc saved first and `email_mode: draft`). Both reuse `pulse/mcp/publish.py`, so `publish.json` idempotency still applies. Nothing on the page can send email, and the recipient address is never shown.
- [x] **Server** (`pulse/dashboard/server.py`): standard-library HTTP + Jinja2, bound to `127.0.0.1`, checks the Host header, and requires an `X-Pulse-Request: 1` header on every POST.
- [x] **Page** (`pulse/dashboard/templates/dashboard.html`): the Stitch colors, typography, layout, and confirm dialogs, filled with real week data. Week picker lists every week under `runs/`.

**Exit criteria**
- [x] `tests/test_dashboard.py` passes (view values, refusals, idempotency against the fake MCP server, HTTP guards).
- [x] The page renders `2026-W51` with real data and matches the Stitch layout at desktop width; the recipient address is not in the HTML.

---

## Phase 7.6 — Dashboard Deployment on Vercel

**Goal:** deploy the Stitch-designed dashboard on Vercel so it can be opened from a hosted URL instead of running `python -m pulse dashboard` locally, while keeping the two publish buttons safe and idempotent.

**Runbook:** [deployment.md](./deployment.md)

**Key differences from local hosting:**
- Vercel runs stateless serverless functions, not a long-running `ThreadingHTTPServer` bound to `127.0.0.1`.
- Vercel's runtime filesystem is read-only/ephemeral, so `publish.json` updates cannot be persisted to local disk across requests.
- Once hosted, the page is reachable outside localhost, so publish endpoints must be protected against unauthorized calls.

**Tasks**
- [x] **Serverless entrypoint:** `api/index.py` exposes a WSGI `app` from `pulse/dashboard/wsgi.py`. `vercel.json` rewrites every path to it (`maxDuration: 60`). Routing and safety checks moved into `pulse/dashboard/app.py` (`DashboardApp`), which the local server (`server.py`) and the Vercel entry share.
- [x] **Dependencies:** dashboard-only `requirements.txt` (Pydantic, PyYAML, python-dotenv, Jinja2, MCP, tzdata; about 68 MB installed). `.vercelignore` leaves out `pyproject.toml`, `runs/`, `data/`, `tests/`, and so on. The tone rule moved to `pulse/themes/tone.py`, so the dashboard never imports numpy, scikit-learn, or pandas (enforced by a test).
- [x] **Data & publish state storage:** `python -m pulse export-dashboard --week <week>` copies a validated week into `deploy_data/runs/<week>/` (read via `PULSE_RUNS_DIR`). Publish records and a per-week lock (`SET NX EX 120`) live in Upstash Redis through its REST API (`pulse/dashboard/state.py`, `KV_REST_API_URL`/`KV_REST_API_TOKEN`). Until Redis has a record for a week, the exported `publish.json` is the starting point. Locally, it still uses `runs/<week>/publish.json`.
- [x] **Access control:** Host allow-list (`DASHBOARD_ALLOWED_HOSTS` plus the Vercel deployment URLs). Optional HTTP Basic auth (`DASHBOARD_USER`/`DASHBOARD_PASSWORD`, constant-time compare). `X-Pulse-Request: 1` is still required on POSTs, along with `no-store`, `nosniff`, `no-referrer`, and `X-Frame-Options: DENY`. Internal errors return a generic message. Vercel Deployment Protection is a manual project setting (see the runbook).
- [x] **Environment variables:** the deployment runs **read-only**: only `PULSE_RUNS_DIR=deploy_data/runs` is set, so no secrets live on Vercel. Without `MCP_API_KEY` the publish endpoints return 403 and the buttons are disabled. Publishing happens locally or in the weekly GitHub Actions job (see [deployment.md §5](./deployment.md#5-environment-variables)).
- [x] **Deploy & smoke test:** live at https://ai-agent-project-mauve.vercel.app/. `2026-W51` renders with real data and its published status. Fixed on the way: Vercel rewrites pass the original path in `__path`, and `.vercelignore` entries are anchored so `pulse/dashboard/templates/` is uploaded.

**Exit criteria**
- [x] `tests/test_dashboard_deploy.py` passes (WSGI routes, host/auth/header guards, Redis state and lock with a fake, snapshot export, no ML imports). A local simulation with a clean `requirements.txt`-only venv and a read-only copy of the deploy files renders `2026-W51`.
- [x] The dashboard is live on Vercel and renders the latest week's pulse matching the Stitch design.
- [ ] Both publish buttons work against the hosted MCP server (`https://google-workspace-mcp-1hcm.onrender.com`) without duplicating the doc section or Gmail draft. (Verified locally; the Vercel deployment is intentionally read-only.)
- [x] Unauthorized requests to publish endpoints are rejected, and no email address or secret appears in the page HTML or client bundle.

---

## Phase 8 — Hardening, Scheduling & Documentation

**Goal:** make it reliable to run every week and easy for others to use.

**Tasks**
- [x] **Error handling** for every case in [architecture §9](./architecture.md#9-error-handling--resilience): empty sources are logged and noted in the manifest, and ingest fails unless one source has at least `window.min_reviews` (50) in-window reviews. Clean fails with per-filter counts if every review is dropped. Fewer than 30 reviews skips k-means refinement (Phase 4). LLM schema failures re-ask twice, then fail the stage. Missing MCP tools fail the step and mark `PartiallyPublished`/`Failed` (Phase 7). After a failure the CLI prints the `--from-stage` command to resume.
- [x] **Observability:** per-stage durations and counts, plus a run `summary` in `manifest.json` (reviews, themes, words, LLM calls, cache hits, tokens, estimated cost from `llm.price_*_per_mtok`) and the prompt version and model in `versions`. The CLI prints the totals. The week-over-week line in the pulse header shows the average-rating change; per-theme share trends are deferred to Phase 10.
- [x] **Scheduling:** GitHub Actions instead of a desktop scheduler. `.github/workflows/weekly-pulse.yml` runs every Monday at 09:00 IST (`30 3 * * 1` UTC): `python -m pulse fetch`, then `python -m pulse run` for the last complete week (`python -m pulse week --previous`), then commits the dashboard snapshot (`deploy_data/`) so Vercel redeploys. Secrets come from repository secrets. `runs/` persists in the private Actions cache, with publish state recovered from `deploy_data/` if the cache expired. Manual runs can pick a week and a dry run.
- [x] **Golden tests** for prompts (`tests/test_golden_prompts.py`): a recorded `gpt-oss-120b` reply for `actions.v2` is replayed through the gateway cache with no network. A prompt change fails the rendered-prompt check until it is re-recorded (`tests/golden/record.py`, `UPDATE_GOLDEN=1`).
- [x] **Integration test:** `tests/test_integration.py` runs a full CLI dry run on the 500-review synthetic fixture. `.github/workflows/ci.yml` runs lint and all tests on every push and pull request.
- [x] **README.md:** setup, MCP server configuration, getting Play Store reviews, dry and full runs, the GitHub schedule, tests, and troubleshooting.
- [x] **Security review:** `tests/test_security.py` checks that `.env`, `data/raw/`, `runs/` and `.vercel/` are git-ignored and untracked, `.env.example` has no values, `mcp.json` has no hard-coded token, and workflows declare least-privilege permissions and read secrets only from repository secrets. The dashboard snapshot no longer contains the recipient address. Narrowing the MCP server's Google scopes is a setting on the server (see the README).

**Outputs:** production-ready weekly pipeline and docs.

**Exit criteria**
- Two weeks of scheduled runs succeed without anyone touching them.
- A new team member can follow the README and produce a dry-run pulse in under 30 minutes.
- All tests pass, and lint is clean.

---

## Definition of Done (Project)

- [ ] Imports public Google Play Store reviews from the last 8–12 weeks.
- [ ] Groups them into **≤ 5 themes**. The pulse shows the **top 3**.
- [ ] The pulse has **3 verbatim, anonymous quotes** and **3 grounded action ideas**.
- [ ] The pulse is **≤ 250 words** and contains **no PII**.
- [ ] The pulse is published to **Google Docs via MCP**.
- [ ] A **Gmail draft** containing or linking to the pulse is created **via MCP**.
- [ ] No custom Google OAuth or REST code. No login-based scraping.

---

## Risks & Mitigations

| Risk | Impact | Mitigation |
| --- | --- | --- |
| No easy public Play Store export for Groww | Blocks Phase 2 | Use Play Console exports if you have access. Otherwise use a public dataset with `FileSource`. The adapter layer keeps this swappable. |
| MCP server tool names and arguments differ | Rework in Phase 7 | The `tool_map.yaml` abstraction plus `list_tools` discovery at startup. |
| Themes are vague or overlap | Low-value pulse | Seed taxonomy with tunable keyword lists, seed-anchored centroids, c-TF-IDF descriptions, manual review of the first runs. |
| PII slips past regex and NER | Privacy breach | Two layers (scrub at ingestion and a final validator), conservative patterns, and publishing blocked on any hit. |
| Hinglish or multilingual reviews | Poor clustering | Language tagging, optional translation for clustering only, original text kept for quotes. |
| Word limit squeezes content | Missing info | Fixed template, short descriptions, and an order for what gets shortened first (quotes are never touched). |

---

## Future Phases (Post-MVP)

- **Phase 9:** Apple App Store ingestion (`AppStoreRssSource`).
- **Phase 10:** Theme tracking across weeks with stable IDs and trend charts.
- **Phase 11:** Slack or Teams delivery via MCP, and an optional human approval step before the draft is created.

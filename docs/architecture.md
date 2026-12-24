# Architecture — Groww Weekly Review Pulse

> Source of requirements: [`problemStatement.md`](./problemStatement.md)

## 1. Purpose & Scope

The system turns public Google Play Store reviews of **Groww** (`com.nextbillion.groww`) into a **one-page weekly pulse**. It then publishes the pulse to **Google Docs** and creates a **Gmail draft**, both through **MCP servers**.

**In scope**

- Importing 8–12 weeks of public reviews (rating, title, text, date, store, version).
- Removing PII, normalizing, and deduplicating reviews.
- Grouping reviews into **≤ 5 themes** and ranking them.
- Writing a **≤ 250-word** note with the **top 3 themes**, **3 verbatim quotes**, and **3 action ideas**.
- Creating or updating a Google Doc, and creating a Gmail draft, via MCP tools.

**Out of scope**

- Apple App Store reviews (deferred for now; Google Play Store only).
- Scraping behind logins or any automation that violates store ToS.
- Writing a custom Google OAuth or REST client (MCP-first is a hard requirement).
- Sending emails automatically (the system only creates a draft).
- Real-time dashboards (the pulse is a weekly batch artifact).

---

## 2. Design Principles

| Principle | How it shows up in the design |
| --- | --- |
| **MCP-first integrations** | All Google Docs and Gmail actions go through an MCP client. No Google SDK and no OAuth code in the repo. |
| **Grounded output** | Quotes are checked against the source text character by character. Action ideas must cite theme IDs. |
| **Privacy by default** | PII is removed at ingestion, before anything is stored or sent to an LLM. A final PII check runs again before publishing. |
| **Deterministic where possible** | Ingestion, filtering, ranking, and validation are plain code. The LLM is used only for labeling, summarizing, and ideation. |
| **Idempotent weekly runs** | Each run has a key based on its ISO week (for example `2026-W51`). Re-running updates the same doc section and replaces the draft instead of creating duplicates. |
| **Auditable** | Every run saves its inputs, intermediate outputs, and final artifacts under `runs/<week>/`. |

---

## 3. High-Level Architecture

```mermaid
flowchart LR
    subgraph Sources["Public Review Sources"]
        A1[Play Store public reviews<br/>pulse fetch → CSV]
    end

    subgraph Pipeline["Pulse Pipeline (Python)"]
        B[Ingestion Adapters]
        C[Normalizer +<br/>PII Scrubber]
        D[Dedup + Window Filter<br/>8–12 weeks]
        E[Theme Engine<br/>≤ 5 themes]
        F[Ranker +<br/>Quote Selector]
        G[Action Idea Generator]
        H[Pulse Composer<br/>≤ 250 words]
        V[Validators<br/>quotes · PII · length]
    end

    subgraph MCP["MCP Layer"]
        M[MCP Client]
        GD[(Google Docs<br/>MCP Server)]
        GM[(Gmail<br/>MCP Server)]
    end

    LLM[[LLM Provider]]
    S[(Run Store<br/>runs/&lt;week&gt;/)]

    A1 --> B
    B --> C --> D --> E --> F --> G --> H --> V
    E <-.-> LLM
    G <-.-> LLM
    H <-.-> LLM
    V -->|pass| M
    M --> GD
    M --> GM
    C & D & E & F & H --> S
```

---

## 4. Component Design

### 4.1 Orchestrator (`pulse/orchestrator.py`)

- The single entry point: `python -m pulse run --week 2026-W51 [--dry-run]`.
- Runs the pipeline stages in order. Each stage reads typed inputs and writes typed outputs, which are saved to the run store.
- Supports `--from-stage <name>`, so a run can resume from saved artifacts (for example, re-running only composition after a prompt change).
- `--dry-run` runs everything except the MCP calls and writes the pulse to `runs/<week>/pulse.md`.

### 4.2 Ingestion Adapters (`pulse/ingest/`)

All adapters share one interface:

```python
class ReviewSource(Protocol):
    name: str
    def fetch(self, since: date, until: date) -> Iterable[RawReview]: ...
```

| Adapter | Input | Notes |
| --- | --- | --- |
| `PlayStoreExportSource` | CSV/JSON file in `data/raw/play/` | Main path. Reads files produced by `pulse fetch` (`*_public_*.csv`) and Play Console exports (`reviews_reviews_*.csv`, UTF-16). Maps columns using a config-driven schema. |
| `FileSource` (generic) | Any CSV/JSON with a column mapping | For hand-curated or third-party public datasets. |

Each adapter checks that its source is a public export or public feed. If a source would need login or session cookies, it is rejected by design.

**Downloading reviews (`python -m pulse fetch`, `pulse/ingest/play_fetch.py`):** uses the open-source `google-play-scraper` library to read the **public, no-login** Play Store review listing for `com.nextbillion.groww` (newest first, 200 per page, with a polite pause between pages). It stops once reviews are older than `fetch.weeks` (default 12) or `fetch.max_reviews` is reached. Reviewer names, avatars, and developer replies are **dropped at download time**. Only `review_id, rating, text, review_date (UTC), app_version, thumbs_up, lang` are written to `data/raw/play/<package>_public_<YYYYMMDD>.csv`.

### 4.3 Normalizer + PII Scrubber (`pulse/clean/`)

1. **Normalize** to the `Review` model (§5): trim whitespace, normalize Unicode (NFC), parse dates to UTC, clamp ratings to 1–5, and detect language.
2. **Drop identifying fields** completely: reviewer name, user ID, avatar URL, device ID, reply author.
3. **Redact PII inside the text** using regex plus named-entity recognition:
   - Emails, phone numbers (Indian and international formats), PAN (`[A-Z]{5}[0-9]{4}[A-Z]`), Aadhaar-like 12-digit numbers, UPI IDs (`\S+@\w+`), bank account and IFSC codes, order and transaction IDs, URLs containing tokens.
   - Personal names (NER `PERSON`) are replaced with `[name]`.
4. Save a **`pii_redactions`** count on each review for auditing. The original text is never stored.

> Verbatim quotes are taken from the **redacted** text. "Verbatim" here means "exactly matches the cleaned review text", so no quote can ever bring back PII.

### 4.4 Dedup + Window Filter (`pulse/clean/filter.py`)

- **Time window:** keep reviews with `review_date` in `[run_date − N weeks, run_date]`, where `N` is configurable from 8 to 12 (default 10).
- **Dedup:** exact hash of `(store, normalized_text)` plus near-duplicate detection (MinHash or embedding cosine similarity > 0.95).
- **Quality filters:** drop empty or emoji-only reviews and reviews with fewer than 3 tokens. Keep non-English reviews but tag them; optionally translate them for theming while keeping the original text for quotes.
- Output includes summary stats: totals per store, rating distribution, and weekly counts.

### 4.5 Theme Engine (`pulse/themes/`)

Fully local and LLM-free: seed-guided classification with embeddings, then c-TF-IDF descriptions.

```mermaid
flowchart TD
    R[Clean reviews] --> EMB[Embed text<br/>TF-IDF or local sentence-transformer]
    SEED[Seed themes<br/>label + description + keywords] --> EMB
    EMB --> SC[Score = cosine to centroid<br/>+ keyword hits]
    SC --> KM[Seed-anchored k-means refinement<br/>k = number of seeds ≤ 5]
    KM --> LAB[Label = seed label<br/>Description = top c-TF-IDF phrases]
    LAB --> OUT[Themes ≤ 5 + assignments + representatives]
```

- **Seed taxonomy:** `themes.seeds` in config lists up to 5 Groww themes, each with a description and keywords. Labels are stable week to week. With no seeds, plain KMeans is used and labels come from top keyphrases.
- **Hard limit:** there are never more than 5 themes. Weak-signal reviews go to the nearest theme, or to an `Other` bucket when there are fewer seeds than `max_themes`. `Other` counts toward the limit and is never shown in the top 3.
- Output: `Theme{id, label, description, review_ids, size, share, avg_rating, keywords, representative_ids}`.

### 4.6 Ranker + Quote Selector (`pulse/rank/`)

**Theme score** (deterministic, with configurable weights):

```
score = w1·share_of_reviews + w2·negativity (1 − avg_rating/5) + w3·week_over_week_growth
```

- The **top 3** themes by score go into the pulse.
- **Quote selection** (one quote per top theme, 3 total):
  1. Candidates are reviews in the theme, ranked by closeness to the centroid, informativeness (length 60–250 characters), and a rating that matches the theme's sentiment.
  2. A sentence-level snippet may be taken, but it must be a **contiguous substring** of the redacted review text.
  3. The validator checks `snippet in review.text_clean`. If it fails, the next candidate is used.
  4. Only `review_id`, `rating`, `store`, and `date (month)` are kept with the quote. No identity data.

### 4.7 Action Idea Generator (`pulse/actions/`)

- Input to the LLM: the top 3 themes (labels, descriptions, sizes, ratings, and 5–8 representative redacted snippets each).
- The prompt requires **exactly 3** ideas. Each must:
  - reference at least one `theme_id`,
  - be concrete (owner type plus an action verb plus a measurable outcome),
  - fit in ≤ 25 words.
- Output is structured JSON validated by a Pydantic schema. Invalid output triggers up to 2 retries with the validation errors sent back to the LLM.

### 4.8 Pulse Composer (`pulse/compose/`)

- Uses a Jinja2 template (`templates/pulse.md.j2`) to render Markdown. An adapter converts it into Google Docs content (headings, bullets, quotes).
- **Fixed structure:**

```
Groww Weekly Review Pulse — Week 2026-W51 (Dec 14–20)
Based on N Play Store reviews · Avg rating: 3.4★ (Δ −0.2)

Top Themes
1. <Theme> — <share>% of reviews, <avg>★ — <one-line description>
2. ...
3. ...

What Users Said
• "<verbatim quote>" — ★2, Play Store
• ...
• ...

Action Ideas
1. <idea> (Theme 1)
2. ...
3. ...
```

- **Word budget:** after rendering, the body is counted (excluding the header line). If it is over 250 words, theme descriptions are shortened first, then action ideas. **Quotes are never edited.**

### 4.9 Validators (`pulse/validate/`)

Validators run before any MCP call. If any one fails, publishing stops.

| Validator | Rule |
| --- | --- |
| `ThemeCountValidator` | Total themes ≤ 5. Exactly 3 shown in the pulse. |
| `QuoteVerbatimValidator` | Each quote is an exact substring of its source review's cleaned text. Exactly 3 quotes. |
| `ActionValidator` | Exactly 3 ideas, each linked to a valid theme ID. |
| `LengthValidator` | Body ≤ 250 words. |
| `PiiValidator` | Re-runs the PII detectors on the final rendered note. Any hit blocks publishing. |

### 4.10 MCP Layer (`pulse/mcp/`)

```mermaid
sequenceDiagram
    participant O as Orchestrator
    participant C as MCP Client
    participant D as Google Docs MCP
    participant G as Gmail MCP

    O->>C: publish(pulse, week)
    C->>D: list_tools / search doc "Groww Weekly Review Pulse"
    alt doc exists
        C->>D: update/append section for week
    else
        C->>D: create_document(title, content)
    end
    D-->>C: doc_id, doc_url
    C->>G: create_draft(to=alias, subject, body + doc_url)
    G-->>C: draft_id
    C-->>O: PublishResult{doc_url, draft_id}
```

- **Client:** uses the official MCP Python SDK (`mcp`) and connects to servers that are set in `config/mcp.json` (stdio or HTTP/SSE). Credentials live **inside the MCP servers' own config**, never in this repo.
- **Tool discovery:** at startup the client calls `list_tools`. A small **tool-mapping layer** (`tool_map.yaml`) maps logical actions (`docs.create`, `docs.append`, `docs.find`, `gmail.create_draft`) to the actual tool names of whichever Docs and Gmail MCP servers are installed. This makes servers easy to swap.
- **Document strategy (configurable):**
  - `per_week`: a new doc each week, titled `Groww Review Pulse — 2026-W51`.
  - `rolling`: one long-lived doc where each week's pulse is added under a dated heading (newest at the top).
- **Email draft:**
  - To: `PULSE_RECIPIENT` (yourself or an alias).
  - Subject: `Groww Weekly Review Pulse — 2026-W51`.
  - Body: the full pulse as plain text or HTML, plus a link to the Google Doc.
  - Idempotency: the `draft_id` is saved in `runs/<week>/publish.json`. On a re-run, the old draft is updated or replaced (if the server supports it) instead of creating a duplicate.

### 4.11 LLM Gateway (`pulse/llm/`)

- A thin wrapper around an OpenAI-compatible chat API. The default provider is **Groq** with model `openai/gpt-oss-120b` (`reasoning_effort: low`). Model, temperature, and token limits are set in config. The API key comes from `GROQ_API_KEY`.
- Every call uses **structured output** (JSON schema) and **low temperature** (0–0.3).
- Prompts are versioned files in `prompts/` (currently `actions.v2.md`; theming uses no LLM). The prompt version and token usage are saved in the run manifest.
- Only **redacted** text is ever sent to the LLM.
- Responses are cached by `(prompt_version, input_hash)` to make re-runs cheaper.

### 4.12 Run Store (`runs/<week>/`)

```
runs/2026-W51/
├── manifest.json        # config snapshot, versions, counts, timings, status
├── reviews.clean.jsonl  # redacted, normalized, filtered reviews
├── themes.json          # ≤5 themes + assignments + scores
├── quotes.json          # selected quotes with review_id refs
├── actions.json         # 3 action ideas
├── pulse.md             # final rendered note
├── validation.json      # validator results
└── publish.json         # doc_id, doc_url, draft_id (absent on dry-run)
```

Raw exports in `data/raw/` are git-ignored and can be deleted after ingestion. Only redacted data is kept in `runs/`.

---

## 5. Data Models (Pydantic)

```python
class RawReview(BaseModel):
    source: Literal["play", "file"]
    external_id: str | None
    rating: int | None
    title: str | None
    text: str
    review_date: datetime
    app_version: str | None
    extra: dict = {}            # discarded after normalization

class Review(BaseModel):
    review_id: str              # sha1(source + external_id or text)
    store: Literal["play"]
    rating: int                 # 1..5
    title_clean: str | None
    text_clean: str             # PII-redacted
    review_date: date
    week: str                   # ISO week, e.g. "2026-W50"
    lang: str
    app_version: str | None
    pii_redactions: int = 0

class Theme(BaseModel):
    theme_id: str               # "T1".."T5"
    label: str
    description: str            # ≤ 20 words
    review_ids: list[str]
    size: int
    share: float
    avg_rating: float
    wow_growth: float | None
    score: float

class Quote(BaseModel):
    theme_id: str
    review_id: str
    text: str                   # exact substring of Review.text_clean
    rating: int
    store: str

class ActionIdea(BaseModel):
    text: str                   # ≤ 25 words
    theme_ids: list[str]

class Pulse(BaseModel):
    week: str
    period: tuple[date, date]
    stats: dict
    top_themes: list[Theme]     # len == 3
    quotes: list[Quote]         # len == 3
    actions: list[ActionIdea]   # len == 3
    markdown: str
    word_count: int
```

---

## 6. Repository Layout

```
AI Agent project/
├── docs/
│   ├── problemStatement.md
│   └── architecture.md
├── config/
│   ├── settings.yaml          # window, weights, theme seeds, doc strategy
│   ├── sources.yaml           # adapter configs + column mappings
│   ├── mcp.json               # MCP server definitions (no secrets)
│   └── tool_map.yaml          # logical action → MCP tool name
├── prompts/
│   ├── label_themes.v1.md
│   ├── actions.v2.md
│   └── compose.v1.md
├── templates/
│   └── pulse.md.j2
├── pulse/
│   ├── __main__.py            # CLI
│   ├── orchestrator.py
│   ├── models.py
│   ├── ingest/                # play_export.py, file_source.py
│   ├── clean/                 # normalize.py, pii.py, filter.py
│   ├── themes/                # embed.py, cluster.py, label.py
│   ├── rank/                  # score.py, quotes.py
│   ├── actions/               # generate.py
│   ├── compose/               # render.py, docs_format.py
│   ├── validate/              # validators.py
│   ├── mcp/                   # client.py, tool_map.py, publish.py
│   ├── llm/                   # gateway.py, cache.py
│   └── store/                 # run_store.py
├── data/raw/                  # git-ignored public exports
├── runs/                      # git-ignored run artifacts
├── tests/
│   ├── fixtures/              # synthetic reviews with planted PII
│   ├── test_pii.py
│   ├── test_quotes_verbatim.py
│   ├── test_themes_limit.py
│   ├── test_length.py
│   └── test_mcp_publish.py    # uses a fake MCP server
├── .env.example               # LLM key, PULSE_RECIPIENT
├── pyproject.toml
└── README.md
```

---

## 7. Configuration

`config/settings.yaml` (example):

```yaml
app:
  name: Groww
  play_package: com.nextbillion.groww
  country: in

window:
  weeks: 10            # allowed 8..12

themes:
  max_themes: 5
  top_n: 3
  seeds:
    - Onboarding & KYC
    - Payments, UPI & Mandates
    - Withdrawals & Settlements
    - App Performance & Bugs
    - Customer Support
    - Charges & Brokerage

ranking:
  weights: { share: 0.5, negativity: 0.3, growth: 0.2 }

pulse:
  max_words: 250
  quotes: 3
  actions: 3

publish:
  doc_strategy: rolling      # rolling | per_week
  doc_title: "Groww Weekly Review Pulse"
  recipient_env: PULSE_RECIPIENT

llm:
  model: "<provider-model>"
  temperature: 0.2
```

Secrets: the LLM API key and recipient address come from `.env`. Google credentials are handled **only** by the MCP servers.

---

## 8. Execution & Scheduling

- **Manual:** `python -m pulse run` (defaults to the current ISO week), or `--dry-run` to preview.
- **Agent-driven:** the same pipeline can run as tools inside an AI agent (for example Cursor or Claude with the same MCP servers). The agent calls `run_pipeline` and then the Docs and Gmail MCP tools directly.
- **Scheduled:** a GitHub Actions workflow (`.github/workflows/weekly-pulse.yml`) every Monday at 09:00 IST. It runs `python -m pulse fetch`, then `python -m pulse run` for the last complete week, then commits the dashboard snapshot to `deploy_data/` so Vercel redeploys. Secrets come from repository secrets, and `runs/` persists in the private Actions cache.

**Run lifecycle:**

```mermaid
stateDiagram-v2
    [*] --> Ingesting
    Ingesting --> Cleaning
    Cleaning --> Theming
    Theming --> Ranking
    Ranking --> Composing
    Composing --> Validating
    Validating --> Publishing: all pass
    Validating --> Failed: any fail
    Publishing --> Done
    Publishing --> PartiallyPublished: Docs ok, Gmail failed
    PartiallyPublished --> Publishing: retry
    Failed --> [*]
    Done --> [*]
```

---

## 9. Error Handling & Resilience

| Failure | Behavior |
| --- | --- |
| Source missing or empty | Warn. Continue if at least one source has ≥ 50 reviews (`window.min_reviews`), otherwise fail with a clear message. If cleaning drops every review, fail with per-filter counts. |
| Too few reviews to cluster (< 30) | Skip k-means refinement. Assign by seed similarity only, still capped at 5. |
| LLM returns invalid JSON or breaks the schema | Retry up to 2 times with validation feedback, then fail the stage (saved artifacts allow a resume). |
| Quote validation fails | Try the next candidate. If no valid quote exists for a theme, use the next-ranked theme. |
| Word count over budget after shortening | Fail validation. Do not publish. |
| PII detected in the final note | Block publishing and log the offending span (masked). |
| MCP server unavailable or tool missing | Retry with exponential backoff (3×). Then mark `PartiallyPublished`, keeping `pulse.md` locally for a manual fallback. |
| Doc created but draft failed | Save the `doc_url`. A re-run skips doc creation and only retries the draft. |

---

## 10. Security & Privacy

- **No credentials in code:** Google auth lives entirely in the MCP servers. The repo only contains server launch configs.
- **PII handling:** identity fields are dropped at ingestion, text PII is redacted before storage or LLM calls, and a final PII check runs before publishing.
- **Data minimization:** raw exports are git-ignored and can be deleted. Only redacted, aggregated artifacts are kept.
- **ToS compliance:** only public exports and public feeds are used. No login-based scraping or session automation.
- **Least privilege:** the Gmail MCP server should be limited to draft creation where possible, and the Docs MCP server to the target folder.

---

## 11. Observability

- Structured JSON logs per stage: duration, input and output counts, LLM tokens, and cost.
- `manifest.json` summarizes each run: config hash, prompt versions, model, review counts, theme sizes, validator results, publish IDs.
- An optional week-over-week comparison of theme shares in the pulse header (for example "Withdrawals ↑ 8 pts").

---

## 12. Testing Strategy

| Layer | Tests |
| --- | --- |
| Unit | PII regex and NER on planted fixtures. Date windowing. Dedup. Scoring math. Word counter. |
| Contract | Quote verbatim checks (property-based: every quote ⊂ source). Theme count ≤ 5. Exactly 3 quotes and 3 actions. |
| LLM | Golden-set tests with recorded responses (cached) to catch prompt regressions. Schema conformance. |
| Integration | End-to-end dry-run on a synthetic 500-review dataset. Publish tests against a **fake MCP server** that records tool calls. |
| Manual QA | A weekly review of the first few published pulses for tone, accuracy, and usefulness of the action ideas. |

---

## 13. Technology Choices

| Concern | Choice | Rationale |
| --- | --- | --- |
| Language | Python 3.11+ | Strong NLP/ML ecosystem and an official MCP SDK. |
| Data models | Pydantic v2 | Typed stage contracts and LLM output validation. |
| Embeddings | `sentence-transformers` (local) or a provider embedding API | Cheap, fast, good enough for short reviews. |
| Clustering | scikit-learn KMeans / HDBSCAN | Simple, deterministic with a fixed seed. |
| PII | Regex + spaCy NER (or Presidio) | Covers structured IDs and personal names. |
| Templating | Jinja2 | Easy to read, separates layout from logic. |
| MCP | `mcp` Python SDK + Google Docs MCP server + Gmail MCP server | Meets the MCP-first requirement. |
| CLI | Typer | Simple subcommands and flags. |

---

## 14. Future Extensions

- Add Apple App Store reviews via a dedicated `AppStoreRssSource` adapter.
- Track themes across weeks (stable theme IDs, trend charts in the doc).
- Slack or Teams delivery through an extra MCP server.
- Per-version breakdown to tie spikes to releases.
- Optional human-in-the-loop approval step before the draft is created.

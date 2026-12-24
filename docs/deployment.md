# Deployment — Dashboard on Vercel

How to deploy the Groww Weekly Review Pulse dashboard (the Stitch-designed page in
`pulse/dashboard/`) to Vercel. This is the runbook for
[Phase 7.6 of the implementation plan](./implementation-plan.md#phase-76--dashboard-deployment-on-vercel).

Only the **dashboard** goes to Vercel. The weekly pipeline (`python -m pulse run`) keeps running
on your machine (or a scheduler), because it needs the ML packages and the raw Play Store data.

---

## 1. What changes when the dashboard leaves localhost

| Local (`python -m pulse dashboard`) | Vercel |
| --- | --- |
| Long-running HTTP server on `127.0.0.1:8765` | Python serverless function (`api/index.py`, WSGI) |
| Reads `runs/<week>/` | Reads the bundled read-only snapshot in `deploy_data/runs/<week>/` |
| Publish records in `runs/<week>/publish.json`, in-process lock | Publish records and a per-week lock in Upstash Redis |
| Only `127.0.0.1:<port>` / `localhost:<port>` accepted as Host | Vercel deployment URLs plus `DASHBOARD_ALLOWED_HOSTS` |
| Only reachable from your machine | Internet-facing: needs Deployment Protection or Basic auth |
| Secrets from `.env` | Secrets from Vercel Project Settings |

Both use the same request handler (`pulse/dashboard/app.py`), page template, and publish code,
so the behaviour is the same.

---

## 2. Architecture

```
Browser ──HTTPS──▶ Vercel (Deployment Protection and/or Basic auth)
                     └─ api/index.py ─▶ pulse/dashboard/wsgi.py ─▶ DashboardApp
                          ├─ reads   deploy_data/runs/<week>/*.json   (bundled, read-only)
                          ├─ publish records + lock ─▶ Upstash Redis (REST API)
                          └─ publish buttons ─▶ Google Workspace MCP server on Render
                                                (append_to_google_doc, create_gmail_draft)
```

---

## 3. What's in the repo

| File | Purpose |
| --- | --- |
| `api/index.py` | Vercel function. Exposes the WSGI `app` |
| `pulse/dashboard/wsgi.py` | Builds the app from env vars (allowed hosts, Basic auth) |
| `pulse/dashboard/app.py` | Routes and safety checks, shared with the local server |
| `pulse/dashboard/state.py` | Publish records and lock: Redis when `KV_REST_API_*` is set, files otherwise |
| `pulse/dashboard/export.py` | `python -m pulse export-dashboard` |
| `deploy_data/runs/<week>/` | Exported week snapshots (`pulse.json`, `pulse.md`, `ranking.json`, `validation.json`, `publish.json`) |
| `vercel.json` | Rewrites every path to the function, `maxDuration: 60`, bundles `pulse/`, `config/`, `deploy_data/` |
| `requirements.txt` | Dashboard-only dependencies (about 68 MB installed; Vercel's limit is 250 MB) |
| `.vercelignore` | Keeps `.env`, `runs/`, `data/`, `tests/`, `pyproject.toml`, etc. out of the upload |

Notes:
- `.vercelignore` leaves out `pyproject.toml` on purpose, so Vercel installs `requirements.txt`
  and not the pipeline's ML stack.
- The exported `publish.json` is the **starting state** for a week until Redis has its own
  record. That is how 2026-W51 shows as already published on Vercel. Error messages and the
  recipient address are removed on export.
- Redis is reached through Upstash's REST API with the standard library, so there's no extra
  package.

---

## 4. Prerequisites

- A Vercel account and the CLI. In PowerShell: `npm.cmd i -g vercel`, then `vercel.cmd login`.
- At least one validated week exported (see §6). `deploy_data/runs/2026-W51/` is already there.
- The Render MCP server running, plus its `MCP_API_KEY`.
- An **Upstash Redis** database: Vercel → your project → Storage → Marketplace → Upstash →
  Redis → connect to the project. This adds `KV_REST_API_URL` and `KV_REST_API_TOKEN`.

---

## 5. Environment variables

Vercel → Project → Settings → Environment Variables. Set them for **Production** (and
**Preview** if you use preview deployments).

**Current setup: read-only.** The live deployment sets only `PULSE_RUNS_DIR=deploy_data/runs`.
Without `MCP_API_KEY` the dashboard runs read-only (`DASHBOARD_READ_ONLY` defaults on): publish
endpoints return 403, unpublished buttons are disabled, and no secrets live on Vercel. Publishing
happens in the weekly GitHub Actions job (§9) or locally. The table below is only needed if you
ever want the buttons to work on Vercel; in that case also turn on access control (§7).

| Name | Value | Notes |
| --- | --- | --- |
| `MCP_API_KEY` | Render MCP server key | Sensitive. Used in `config/mcp.json` as `Bearer ${MCP_API_KEY}` |
| `PULSE_DOC_ID` | Google Doc URL or ID | Same value as local `.env` |
| `PULSE_RECIPIENT` | Draft recipient | Sensitive. Never rendered: the page only shows "Recipient configured" |
| `PULSE_RUNS_DIR` | `deploy_data/runs` | Required: the function can't see `runs/` |
| `KV_REST_API_URL`, `KV_REST_API_TOKEN` | set by Upstash | `UPSTASH_REDIS_REST_URL` / `UPSTASH_REDIS_REST_TOKEN` also work |
| `DASHBOARD_USER`, `DASHBOARD_PASSWORD` | your choice | Optional Basic auth. Set both or neither |
| `DASHBOARD_ALLOWED_HOSTS` | e.g. `pulse.example.com` | Only for custom domains. `*.vercel.app` deployment URLs are allowed automatically |
| `LOG_LEVEL` | `INFO` | Optional |

`GROQ_API_KEY` is **not** needed. The dashboard never calls the LLM.

Leave `publish.email_mode: draft` in `config/settings.yaml` (the default). The dashboard refuses
to run the email step in any other mode, so nothing is ever sent from Vercel.

**Without `KV_REST_API_*` the function falls back to files, which don't persist on Vercel.**
Publishing would still work, but the "already done" state could be lost. Always connect Upstash
before using the buttons.

---

## 6. Deploy

```powershell
cd "D:\AI Agent project"

# 1. Make sure everything passes locally
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .

# 2. Export each week the dashboard should show (validated weeks only)
.\.venv\Scripts\python.exe -m pulse export-dashboard --week 2026-W51

# 3. Link the folder to a Vercel project (first time only), then deploy a preview
vercel.cmd link
vercel.cmd deploy

# 4. Promote to production once the preview checks out
vercel.cmd deploy --prod
```

The repo is on GitHub (`newtotech92-humanoid/AI-agent-project`) and connected to Vercel, so
every push to `main` deploys automatically, including the weekly snapshot commits.
`deploy_data/` is committed on purpose (it is not git-ignored).

---

## 7. Access control

The publish buttons write to your Google Doc and Gmail, so the deployment must not be public.
Use one or both of these:

1. **Vercel Deployment Protection:** Project → Settings → Deployment Protection → **Vercel
   Authentication**, applied to all deployments, production included. Only your Vercel team
   can open the page.
2. **Basic auth in the app:** set `DASHBOARD_USER` and `DASHBOARD_PASSWORD`. Every request then
   needs that login (the browser shows a sign-in prompt).

Always on, whatever you choose: Host allow-list, `X-Pulse-Request: 1` on every POST, no CORS
headers, `X-Frame-Options: DENY`, and generic error messages (details only in Vercel logs).

---

## 8. Smoke test after each deploy

- [ ] Signed out, `https://<project>.vercel.app/` asks for Vercel login or Basic auth.
- [ ] Signed in, `/` redirects to `/weeks/2026-W51`, and the page matches the Stitch layout:
      1,298 reviews, 3.0★, three top-theme cards, the all-themes table, quotes and action ideas.
- [ ] The week dropdown lists every exported week.
- [ ] View source: neither the recipient address nor any secret appears in the HTML.
- [ ] 2026-W51 shows **Saved to Google Doc** and **Gmail draft created**, and both buttons are
      disabled. This comes from the exported `publish.json`.
- [ ] On a new week: **Save to Google Doc** adds exactly one section to the doc, and clicking
      again doesn't add another. **Create Gmail draft** then creates exactly one draft (check
      Gmail → Drafts) and sends nothing. In Upstash's data browser, `pulse:publish:<week>`
      shows both steps as `done`.
- [ ] Requests that must be refused:
      ```powershell
      curl.exe -s -o NUL -w "%{http_code}`n" -X POST https://<project>.vercel.app/api/weeks/2026-W51/doc
      ```
      Expect `401` (Deployment Protection or Basic auth) or `403` (missing header).
- [ ] Vercel → Logs show no stack traces with secrets for these requests.

---

## 9. Weekly routine

Automated by GitHub Actions (`.github/workflows/weekly-pulse.yml`, every Monday 09:00 IST):
it fetches reviews, runs and publishes last week's pulse, then runs
`python -m pulse export-dashboard` and commits `deploy_data/`. Vercel's Git integration
redeploys on that commit, and the new week appears in the dropdown. Setup is in the
[README](../README.md#4-weekly-schedule-github-actions).

To do it by hand instead:

1. `python -m pulse fetch`, then `python -m pulse run --week <week>` (publishes the Doc and draft).
2. `python -m pulse export-dashboard --week <week>` (refuses if validation failed).
3. Commit and push `deploy_data/` (or `vercel.cmd deploy --prod`).

---

## 10. Troubleshooting

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| Build fails: function too large | Vercel installed `pyproject.toml` | Make sure `.vercelignore` still lists `pyproject.toml` |
| 403 "Forbidden host" | Custom domain not allowed | Add it to `DASHBOARD_ALLOWED_HOSTS` and redeploy |
| Page says "No pulse yet" | `PULSE_RUNS_DIR` unset, or week not exported | Set `PULSE_RUNS_DIR=deploy_data/runs`. Export the week and redeploy |
| "Couldn't reach the publishing server" | Render cold start, wrong `MCP_API_KEY`, or Redis unreachable | Retry once Render is awake. Check Vercel logs for `publish step failed` and the error |
| Function timeout (504) | MCP call took longer than 60 s | Open the Render URL first to wake it, then retry. Raise `maxDuration` if your plan allows |
| "Another publish is in progress" | Another click is running, or a crash left the lock | Wait up to 120 s (the lock expires), or delete `pulse:lock:<week>` in Upstash |
| Button shows done but nothing in the doc | Wrong state in Redis or in the exported `publish.json` | Fix or delete `pulse:publish:<week>` in Upstash, and re-export the week |
| "Save to Google Doc first" | Doc step not done for that week | Run the doc step first. This is intentional |
| 500 at startup: "set both DASHBOARD_USER and DASHBOARD_PASSWORD" | Only one of the two is set | Set both, or remove both |

---

## 11. Rollback

- Vercel → Deployments → pick the last good deployment → **Promote to Production**
  (or `vercel.cmd rollback`).
- Publish records are in Redis, not in the deployment, so rolling back the code never
  re-publishes a week that is already marked done.

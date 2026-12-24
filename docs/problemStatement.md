# Problem Statement — Groww Weekly Review Pulse

## Overview

Build an AI agent workflow for the **Groww** platform ([Groww Stocks, Mutual Fund, IPO – Apps on Google Play](https://play.google.com/store/apps/details?id=com.nextbillion.groww&hl=en_IN)) that turns raw mobile-store feedback into a scannable weekly pulse for the team: what users care about, what they actually said, and what to do next.

Reviews are already public; the agent aggregates, themes, summarizes, and delivers that insight through familiar surfaces—**Google Docs** for the written pulse and **Gmail** for a draft email—using **MCP (Model Context Protocol)** servers rather than custom OAuth/REST API wiring.

---

## End-to-End Flow

1. **Ingest Reviews:** Pull recent Google Play Store reviews for Groww (`com.nextbillion.groww`) from roughly the last **8–12 weeks** (using public review exports with fields such as rating, title, text, and date). *(Apple App Store reviews are out of scope for now.)*
2. **Cluster & Summarize:** Group reviews into **at most 5 themes** and distill them into a concise, one-page weekly pulse note.
3. **Publish Pulse:** Write or update the weekly pulse note in **Google Docs** so stakeholders can read it.
4. **Draft Distribution:** Create a **Gmail** draft email addressed to yourself (or an alias) containing the weekly note or a clear link/pointer to it.

---

## Deliverables

The weekly one-page pulse must include:

- **Top 3 Themes:** A subset of the clustered themes (max 5 total) representing what users are talking about most (e.g., onboarding, KYC, payments, statements, withdrawals—tailored to Groww).
- **3 Real User Quotes:** Verbatim snippets from actual reviews (no invented wording, stripped of any PII).
- **3 Action Ideas:** Concrete, actionable next steps grounded in the identified themes.
- **Gmail Draft:** A draft email containing the weekly note (or a clear pointer to the Google Doc) ready to send to yourself or an alias.

---

## Target Audience

| Audience | Why It Helps |
| --- | --- |
| **Product / Growth** | Prioritize fixes and improvements from real user signals |
| **Support** | Align messaging with what users are actually saying |
| **Leadership** | One-page health check without drowning in raw reviews |

---

## Integrations (MCP-First)

- **Google Docs & Gmail via MCP:** Use MCP servers/connectors for Google Docs (creating/updating the pulse document) and Gmail (creating the draft email).
- **No Direct Google API Wiring:** Do not build bespoke OAuth clients or manual REST API integrations as the primary path. Rely on MCP tools to keep integrations consistent and avoid duplicating auth and HTTP plumbing.

---

## Key Constraints

- **Reviews:** Use public review exports only—no scraping behind store logins or ToS-violating automation.
- **Time Window:** Roughly the last **8–12 weeks** of reviews.
- **Themes:** Maximum **5 themes** for clustering; highlight the **top 3** in the written pulse.
- **Length:** Keep the weekly note scannable and **≤ 250 words** where applicable.
- **Privacy (No PII):** Do not include any personally identifiable information—no usernames, emails, device IDs, or other identifiable reviewer data in any artifact. All quotes must be anonymous/stripped as needed.

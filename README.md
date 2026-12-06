# Milestone 5 — Groww Review Intelligence + Approval-Gated MCP Workflow

Turn 8–12 weeks of public Groww reviews into:

1. **Review intelligence** — 5 themes, top 3 by negative evidence, 3 verbatim quotes, and one recurring fee/charge confusion.
2. **Weekly product pulse** — at most 250 words, with top themes, quotes, one key observation and 3 product actions.
3. **Fee explainer** — at most 6 neutral, facts-only bullets, exactly 2 official Groww links and a `Last checked` date.
4. **Two real MCP actions after human approval** — append the payload to a Notion page and create a Gmail draft. **No email is ever sent.**

Product: **Groww** ([groww.in](https://groww.in)).

**Live app:** <https://milestone5-henna-mu.vercel.app> — same approval-gated workflow; operator passcode required before any write.  
**Code:** <https://github.com/KoushikP1929/milestone5>

---

## Deliverables map

| Deliverable | Path |
|---|---|
| Prototype | Code: <https://github.com/KoushikP1929/milestone5> · Hosted app: <https://milestone5-henna-mu.vercel.app> |
| Weekly pulse (Markdown) | `outputs/weekly_pulse.md` |
| Weekly pulse (PDF / DOCX) | `outputs/weekly_pulse.pdf`, `outputs/weekly_pulse.docx` |
| Fee explainer (Markdown / PDF / DOCX) | `outputs/fee_explainer.md`, `outputs/fee_explainer.pdf`, `outputs/fee_explainer.docx` |
| Exact document/email payload | `outputs/doc_payload.json`, `outputs/email_subject.txt`, `outputs/email_body.md` |
| Reviews CSV sample (60 rows) | `data/reviews_sample.csv` |
| Full sampled analysis CSV (800 rows) | `data/reviews.csv` |
| Full 12-week review CSV (10,825 rows) | `data/reviews_full.csv` |
| Reproducible source list (6 URLs) | `sources.csv` |
| Review/approval screenshots | `outputs/screenshots/01-review-screen.png`, `outputs/screenshots/02-rejection-result.png` |
| Real approved-run evidence | written by the MCP tools after approval: `outputs/notes_doc.json`, `outputs/notes_doc.md`, `outputs/email_draft.eml`, `outputs/email_draft.md` |
| Approval audit trail | `data/audit_log.jsonl` |

---

## Data

| Field | Value |
|---|---|
| Source | Google Play, public reviews — `com.nextbillion.groww`, India, newest |
| Source URL | https://play.google.com/store/apps/details?id=com.nextbillion.groww |
| Secondary source attempted | Apple App Store RSS, app id `1404871703` — returned no usable entries, so the analysis is Play-only |
| Window | **2026-09-13 → 2026-12-05** (12 weeks) |
| Reviews in window | **10,825** |
| Sampled for analysis | **800** |
| Sampled ratings | 1★ 504 · 2★ 73 · 3★ 124 · 4★ 26 · 5★ 73 |
| PII handling | Reviewer names are not stored; free text is scrubbed for PAN, Aadhaar, email, phone and long numeric IDs before saving |

**Sampling rule (auditable):** every fee-flagged review + every 1–3★ review, then a seeded random fill of 4–5★ reviews up to 800. A pure newest-first sample of a 4.9★ app hides the support and fee signal the brief asks us to find. The rule and all counts are in `data/ingest_stats.json`.

`reviews_sample.csv` is a 60-row preview. `reviews.csv` is the exact 800-row input used by the pipeline.

---

## The identified fee issue

**Label:** Hidden charges and unexpected DP fees.

**What users actually report:** money leaves the account as brokerage, DP charges and statutory deductions (GST, STT, stamp duty) without a clear up-front explanation, so a trade that looked profitable ends with a lower balance. Several reviewers call these “hidden charges”; others discover the DP charge only when they sell.

**Evidence from the 800-review sample:**

| Signal | Count |
|---|---|
| Reviews tagged with the fee aspect | 277 |
| Fee-theme reviews rated 3★ or lower | 187 |
| Fee-flagged reviews (keyword rule) | 290 |
| `charge` / `brokerage` / `hidden` / `deducted` / `dp_charge` | 213 / 87 / 19 / 18 / 5 |

The pipeline refuses to produce a fee issue if fewer than 20 negative fee-theme reviews exist (`MIN_FEE_EVIDENCE`). It cannot invent a fee narrative from thin evidence.

**Exactly two official links are used in the explainer:**

1. [Brokerage Charges & Pricing — Groww](https://groww.in/pricing)
2. [What are DP charges (depository participant charges)? — Groww Help](https://groww.in/help/payments/payments-charges/what-are-dp-charges-depository-participant-charges-1)

`sources.csv` contains six checkable URLs total, including Groww help pages and SEBI/AMFI references; only the two above may appear in the short explainer.

---

## How the workflow runs

```text
Google Play public reviews
        │  src/ingest.py  (collect, scrub PII, sample)
        ▼
data/reviews.csv  +  data/ingest_stats.json
        │  src/intelligence.py  (deterministic 5-aspect tagging + Gemini labels)
        ▼
data/intelligence.json  (5 themes, top 3, 3 verbatim quotes, fee issue)
        │  src/generators.py  (Gemini prose + hard contract validation + fallbacks)
        ▼
outputs/weekly_pulse.md, fee_explainer.md, doc_payload.json, email_*
        │  HUMAN APPROVAL GATE  (FastAPI screen or CLI)
        ▼
src/approval.py  ──  MCP stdio  ──►  src/mcp_server.py
                                        ├── append_to_notes_doc  → real Notion API
                                        └── create_email_draft   → Gmail drafts.create (never send)
```

**Clustering is not a black box.** Every review is tagged against five aspect vocabularies (`fees`, `reliability`, `support`, `money_movement`, `experience`), so membership can be checked line by line. Gemini names the clusters and writes neutral summaries; if it fails, deterministic labels and summaries are used. The top 3 are ranked by **negative count first, then volume**. Quotes are extracted as exact substrings of the stored review text, never regenerated by the model.

**Validation is enforced in code, not just in prompts:**
- pulse ≤ 250 words, measured after rendering, with progressive trimming;
- explainer 3–6 bullets, each ≤ 32 words;
- exactly 2 links, both from the official allow-list;
- exactly one `Last checked: YYYY-MM-DD` line;
- no advice language, no links inside bullets, no new/ungrounded numbers, no numbers spelled as words;
- deterministic explainer fallback if the model output fails any rule.

---

## Approval gate

**Location in the UI:** the green **“Step 3 — Human approval gate”** panel at the bottom of the review screen (`http://127.0.0.1:8000/`). The operator types their name and chooses:

- **Approve & write to Notion + Gmail draft**
- **Reject — do nothing**

The exact payload is shown on the same screen before the buttons. A rejection performs **zero tool calls**. An approval invokes **exactly two** MCP tools over stdio.

**CLI alternative:**

```powershell
python -m src.cli approve
# type "approve" to proceed; anything else rejects
```

**Audit trail:** every decision and tool call is appended to `data/audit_log.jsonl` with a UTC timestamp, approver, payload hash and result. A failed integration is recorded as a failure — the gate never fabricates success.

The generation pipeline has no tool handle at all. `src/approval.py` is the only caller of `src/mcp_client.py`, and the client starts `src/mcp_server.py` in a fresh process for each call.

---

## Setup

### 1. Python environment

```powershell
cd "milestone 5"
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt
```

### 2. Environment file

Copy `.env.example` to `.env` and fill in:

```ini
GEMINI_API_KEY=your-gemini-api-key
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_FALLBACK_MODEL=gemini-3.1-flash-lite

NOTION_TOKEN=
NOTION_PAGE_ID=

GMAIL_CREDENTIALS_FILE=secrets/credentials.json
GMAIL_TOKEN_FILE=secrets/token.json
GMAIL_DRAFT_TO=

APP_TIMEZONE=Asia/Kolkata
```

`.env`, `secrets/` and `.venv/` are git-ignored. The repo contains no credentials.

### 3. Notion

1. Create an internal integration at <https://www.notion.so/my-integrations>.
2. Copy the integration token into `NOTION_TOKEN`.
3. Open the target Notion page → **Share** → invite the integration.
4. Put the page ID or page URL in `NOTION_PAGE_ID`.

### 4. Gmail (draft-only)

1. In Google Cloud, enable the **Gmail API**.
2. Create an OAuth client of type **Desktop app** and save the JSON as `secrets/credentials.json`.
3. Run:

```powershell
python -m src.integrations.gmail_auth
```

The one-time flow writes `secrets/token.json` with the **`gmail.compose`** scope only. The adapter has no send method and returns `"sent": false`.

### 5. Collect and generate

```powershell
# 12 weeks, up to 15,000 fetched, 800 analysed
python -m src.ingest --weeks 12 --max-fetch 15000 --max-rows 800 --refresh

# build intelligence + pulse + explainer + email payload
python -m src.cli run

# optional readable copies
python -m src.export_docs
```

### 6. Review and approve

```powershell
python -m src.cli serve
# open http://127.0.0.1:8000/
```

Or use the CLI gate: `python -m src.cli approve`.

### 7. Useful checks

```powershell
python -m src.cli status   # readiness, no secrets printed
python -m src.cli tools    # MCP tool list + JSON schemas
python -m pytest -q        # 40 tests
```

---

## Hosted app on Vercel

The public deployment runs the **full workflow**, not a mock. It serves the same review screen and, after the operator enters the passcode, calls the two MCP tools against real Notion and Gmail.

| Item | Value |
|---|---|
| URL | <https://milestone5-henna-mu.vercel.app> |
| Entrypoint | `api/index.py` imports `app:app`; Vercel runs it as a FastAPI function |
| Function config | `vercel.json`: `maxDuration` 60; bundles `src/`, `app.py`, `templates/`, `outputs/`, `data/`, `sources.csv` |
| Write access | Only with the correct `APPROVAL_PASSCODE`; a missing/wrong PIN returns **403 before any tool call**. If the env var is absent on a serverless host, the gate **fails closed** (no writes). |
| Persistence | Vercel's filesystem is read-only, so `src/paths.py` redirects writes to `/tmp/milestone5`. Hosted evidence/audit files are ephemeral; the canonical copies are committed in this repo. |
| Email | `drafts.create` only; there is no send method |
| Health check | `GET /api/mcp-tools` starts the MCP stdio server and lists its two tools **without writing**; `GET /api/status` reports readiness |

**Verified on the live deployment:** `/health`, `/api/status`, `/api/payload` and `/api/mcp-tools` all return 200; readiness is `gemini/notion/gmail = true`; the MCP server exposes `append_to_notes_doc` and `create_email_draft`; a wrong PIN returns 403 and a correct-PIN rejection returns 200 with *“No actions were taken”*.

Set these in **Vercel → milestone5 → Settings → Environment Variables** for **Production + Preview**:

| Name | Purpose |
|---|---|
| `GEMINI_API_KEY` | Generation / re-run |
| `NOTION_TOKEN` | Notion append |
| `NOTION_PAGE_ID` | Target page ID (`42e2ec76498680819340d9ab3f306582`) |
| `GMAIL_TOKEN_JSON` | Full authorized-user JSON, including the refresh token |
| `APPROVAL_PASSCODE` | Server-side gate for `/approve` and `/run` |

Secret values are stored as encrypted/sensitive Vercel variables and are never committed. The passcode is shared with the operator out of band and is not in this README.

Redeploy after changing code, env vars, or generated artifacts:

```powershell
npx vercel deploy --prod --yes
```

`vercel.json`, `api/`, `src/` and `.vercelignore` are committed. `.vercel/`, `.env`, `.env.local` and `secrets/` are git-ignored.

---

## Real approved run (completed)

The approval gate was exercised with the real credentials on **2026-12-06 22:20 IST** (approver `koushik`):

| Evidence | Value |
|---|---|
| Approval decision | `approved: true`, payload SHA `28accff2dff5be70` |
| `append_to_notes_doc` | `ok: true`; 38 blocks verified on the Notion page, ending with both official links and `Last checked: 2026-12-06` |
| `create_email_draft` | `ok: true`; Gmail draft id `r8715215194036297210`, subject verified, recipient blank |
| Email sent | **No** — the adapter only calls `drafts.create` and has no send method |
| Local copies | `outputs/notes_doc.json`, `outputs/notes_doc.md`, `outputs/email_draft.eml`, `outputs/email_draft.md` |
| Audit trail | `data/audit_log.jsonl` (submitted → approved → both tool calls → finished) |

A rejection run is also recorded: it produced `actions_blocked` with zero tool calls.

---

## MCP tools

The server (`src/mcp_server.py`) exposes exactly two tools:

| Tool | Arguments | Effect |
|---|---|---|
| `append_to_notes_doc` | `date`, `top_themes`, `weekly_pulse`, `identified_fee_issue`, `explanation_bullets`, `source_links` | Appends a formatted entry to the configured Notion page and writes a local evidence copy |
| `create_email_draft` | `subject`, `body` | Creates a Gmail draft through `drafts.create`; never sends |

Both tools validate their input before touching an external API. For example, `source_links` must contain exactly two allow-listed URLs, `weekly_pulse` must be ≤ 250 words, and the email subject must match:

```text
^Weekly Product Pulse \+ Customer Clarification — .+$
```

Run `python -m src.cli tools` to see the live schemas.

---

## Tests

```powershell
python -m pytest -q
# 40 passed
```

Coverage includes:

- 5-aspect tagging, top-3 ranking and verbatim quote extraction;
- refusal when fee evidence is too weak;
- pulse word cap with hostile input;
- explainer bullet/link/date/advice/number validation;
- PII scrubbing and the sampling rule;
- rejection ⇒ zero tool calls, approval ⇒ exactly two calls;
- MCP tool schemas and pre-flight input rejection.

---

## Repository layout

```text
milestone 5/
├── app.py                      FastAPI review + approval console
├── templates/                  index / result / error screens
├── src/
│   ├── ingest.py               Play Store collection, PII scrub, sampling
│   ├── intelligence.py         5-aspect clustering, top 3, quotes, fee detection
│   ├── generators.py           pulse + explainer generation and validation
│   ├── sources.py              official facts and allow-listed URLs
│   ├── pipeline.py             offline orchestration
│   ├── approval.py             approval gate + audit log
│   ├── mcp_client.py           stdio MCP client
│   ├── mcp_server.py           MCP server exposing the two tools
│   ├── tools.py                real tool implementations + evidence copies
│   ├── export_docs.py          Markdown → PDF/DOCX
│   ├── cli.py                  run / approve / serve / status / tools
│   └── integrations/           Notion and Gmail adapters
├── data/                       reviews, stats, intelligence, audit log
├── outputs/                    pulse, explainer, payload, email, screenshots
├── tests/                      40 tests
├── sources.csv                 6 checkable source URLs
├── requirements.txt
├── requirements-dev.txt
└── .env.example
```

---

## Design notes and limitations

- **No simulated success path.** If Notion or Gmail is not configured, the tool returns a readable error and the audit log records it. The UI shows the failure; it never shows a fake “done”.
- **Gemini is optional at generation time.** `python -m src.cli run --no-llm` uses deterministic labels, summaries, pulse actions and the six-bullet fee fallback. This keeps the workflow usable when the free-tier quota is exhausted.
- **The pulse and explainer are drafts.** The email action creates a Gmail draft only; a human still reviews and sends it in Gmail.
- **Google Play is the practical source.** Apple’s public RSS returned zero usable entries for this app during collection; this is recorded in `data/ingest_stats.json` rather than hidden.
- **Fee facts are copied from official Groww pages.** The explainer is not investment advice and says so in the document.
- **The analysis window ends 2026-12-05**, the latest review date available at collection time. `Last checked` is the generation date in `Asia/Kolkata`.

---

## Submission checklist

- [x] Prototype repository (this repo)
- [x] Weekly pulse ≤ 250 words
- [x] Fee explainer ≤ 6 bullets, 2 official links, `Last checked`
- [x] 3 verbatim quotes and 3 product actions
- [x] Reviews CSV sample (`data/reviews_sample.csv`)
- [x] 4–6 source URLs (`sources.csv`)
- [x] Approval gate + audit log
- [x] Screenshots of review screen and rejection path
- [x] Real approved run against Notion + Gmail — 38 Notion blocks, draft `r8715215194036297210`, nothing sent
- [x] Public GitHub URL with secrets scrubbed — <https://github.com/KoushikP1929/milestone5>
- [x] Hosted app on Vercel with passcode-gated approval — <https://milestone5-henna-mu.vercel.app>

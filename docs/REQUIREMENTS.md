# AI Data Analyst: Product and Production Requirements

**Version** 1.2 · **Status** MVP built (LangGraph agent, saved conversations, any-format data, agent-written HTML reports); production hardening pending · **Last updated** 2026-12-14

This document does two things:

1. **Analyses the original project brief.** What holds up, what is missing, and what would break in production.
2. **States the requirements** for a production-grade version. Each one is numbered, testable, and marked with its status in this repository.

Status key: ✅ built and tested in this repo · 🟡 partly built · ⬜ not started (production work)

---

## 1. Summary

A user uploads a tabular dataset and asks a business question in plain English. An LLM agent plans the analysis, writes and runs read-only SQL and sandboxed Python, fixes its own errors, digs into whatever stands out, and returns 2–4 charts with a short report. Every step is visible, and every number in the report is checked automatically against query results.

**Target users:** non-technical managers who need answers to "why" questions, and analysts who want a fast first pass.

**Positioning:** a portfolio-grade demo with a measured accuracy score. The bar is *"show me how you know it's right"*, not *"it looks clever"*.

---

## 2. Analysis of the original brief

### 2.1 What is strong

- **A clear, demoable scenario** (*"Why did parts revenue fall in Q3?"*) that exercises planning, SQL, drill-down and communication in a single question.
- **Transparency as a feature.** Showing plan, code and results is what earns trust from business users and interviewers alike.
- **Guardrails and evaluation are first-class.** Read-only SQL, sandboxing, a step limit, grounding and an eval set put it well above typical "chat with your CSV" projects.
- **The scope fits the job.** It covers the skills Data/BI/AI-analyst roles screen for.

### 2.2 Gaps and risks found, and how this design closes them

| # | Gap or risk in the brief | Why it matters | Resolution |
|---|---|---|---|
| A1 | "Grounded numbers" is stated as a rule but has no enforcement mechanism | LLMs do arithmetic in their heads and round inconsistently; a rule in a prompt is not a guarantee | **Automatic grounding check** (FR-6.4): every number in the report is extracted and matched, at its displayed precision, against values the agent was actually shown. Ungrounded numbers are flagged in the UI and fail "correct reasoning" in the eval |
| A2 | "No file system access" for Python is hard to guarantee in-process | A plain `exec` or subprocess can read secrets and reach the network | Two layers: a locked-down child process (no inherited env or API keys, CPU and memory limits, timeout, permanent audit hook blocking network, subprocess, file writes and reads outside the interpreter). **Production adds OS isolation** (container with no network, read-only root, seccomp) (NFR-SEC-3) |
| A3 | "SQL is limited to SELECT" via string checks is bypassable | `COPY`, `ATTACH`, `read_csv('/etc/...')` and multi-statement tricks | Two layers: an AST-based guard (sqlglot) with a table allowlist, **plus** DuckDB `enable_external_access=false` and `lock_configuration=true` |
| A4 | Prompt injection through the data | A cell like "ignore previous instructions…" reaches the model inside tool results | Data is always delivered as tool results, never as instructions. The system prompt says cell contents are data. Tools have no side effects beyond the session, so the impact is bounded |
| A5 | Privacy: raw rows go to an LLM provider | Uploaded data may be confidential | Only query results go to the model (capped at 50 rows and 6 KB per result), never the full file. Disclosed in the UI. Production adds data-retention settings and a PII scan on upload (FR-1.6) |
| A6 | Ambiguous business definitions ("Q3" of which year? gross or net revenue?) | Correct SQL with the wrong definition gives a wrong answer | The agent must state definitions and assumptions in caveats, and use the most recent matching period. Production adds an optional semantic layer: metric definitions per dataset (FR-2.4) |
| A7 | "Correct reasoning" in the eval is undefined | Without a definition, the score can't be reproduced | Defined: correct answer **and** all report numbers grounded **and** every driver cites evidence **and** the run finished within limits (§9.3) |
| A8 | "Why" questions are hard to score automatically | Free text varies | Keyword-group rubric per question (e.g. *Midwest* + *Hydraulics* + *cancel/supply*). An LLM-as-judge rubric is planned as a second scorer (EV-6) |
| A9 | The step limit (15) can starve "why" questions | A forced stop with no answer is worse than a partial answer | On hitting the limit, the agent must submit what it has, with caveats. Steps per question are tracked in the eval to tune the limit |
| A10 | Cost and latency are not budgeted | Agent loops can cost dollars per question | Per-question cost metering, prompt caching of the system prompt, schema and conversation, and a capped context. Targets in NFR-COST |
| A11 | No demo data defined beyond one example file | The eval needs a known truth | Three synthetic datasets with **planted root causes** and deterministic generation (data/README.md) |
| A12 | Large or messy uploads | Real CSVs are dirty and large | Size and row limits, type inference, missing-value reporting in the profile. Production adds encoding detection, Excel/Parquet support and sampling (FR-1.x) |
| A13 | Multi-user, persistence and auth are not mentioned | Required for anything beyond a local demo | Phase 2 requirements (FR-8, NFR-SEC-5) |

---

## 3. Goals, non-goals and success metrics

**Goals**
- G1. Answer descriptive and diagnostic ("why") questions about one uploaded dataset correctly, with visible evidence.
- G2. Never present a number that did not come from the data.
- G3. Say clearly when the data cannot answer a question.
- G4. Be cheap and fast enough for interactive use.

**Non-goals (v1)**
- Forecasting, causal inference, or ML model training.
- Writing back to data sources, or connecting to production databases (CSV upload only).
- Joining across many uploaded datasets with unknown keys (several tables are supported; automatic join discovery is not).
- Replacing analyst sign-off on decisions.

**Success metrics (release gates in §9.4)**

| Metric | Target |
|---|---|
| Correct answer, all eval questions | ≥ 85% |
| Correct answer, "why" questions | ≥ 75% |
| Unanswerable questions correctly declined | ≥ 90% |
| Reports with all numbers grounded | ≥ 95% |
| Median time per question | ≤ 90 s |
| Median cost per question | ≤ $0.25 |

---

## 4. Users and core journey

| Persona | Need | Design implication |
|---|---|---|
| Business manager (primary) | A trustworthy answer in plain language, fast | Headline-first report, charts with takeaway titles, no SQL in the report |
| Analyst | A fast first pass, and the ability to verify and reuse the work | Every query and result visible and copyable; result ids cited per finding |
| Reviewer / interviewer | Evidence that it is correct | Grounding badge, eval scores in the README |

**Journey:** upload → automatic profile → ask → plan → execute and self-correct → drill down → report (charts, drivers, caveats, next questions) → follow-up in the same context.

---

## 5. Functional requirements

### FR-1 Data ingestion and profiling

| ID | Requirement | Status |
|---|---|---|
| FR-1.1 | Accept one or more files per conversation: CSV/TSV/TXT (any delimiter, compressed too), Excel (every sheet), JSON (records, nested, several record lists), JSON Lines, Parquet, Feather, SQLite, XML. Each table is named after its file (and sheet / key / table) | ✅ |
| FR-1.2 | Reject files over the size limit (default 200 MB) or row limit (default 5M) with a clear message | ✅ |
| FR-1.3 | Infer column types (numbers, dates, booleans, text) over the full file | ✅ |
| FR-1.4 | Profile automatically, without the LLM: row count, column types, % missing, distinct counts, numeric and date ranges, top values for low-cardinality columns | ✅ |
| FR-1.5 | Show a plain-language summary (e.g. *"47,962 rows from 2024-01-01 to 2025-09-30; 5 regions; 320 parts"*) and a data preview | ✅ |
| FR-1.6 | Detect likely PII columns (emails, phone numbers, names) and warn before analysis; option to exclude them from what the model sees | ⬜ |
| FR-1.7 | Normalise structure: snake_case column names (original kept and shown), nested JSON flattened, Excel title rows skipped, numbers stored as text (`$1,234`, `12%`, `(300)`) and dates converted, leading-zero codes kept as text; detect delimiter and fall back on encoding errors | ✅ |
| FR-1.8 | Wide tables (100+ columns) summarised for the model without overflowing context | ✅ (first 120 columns profiled in full) |

### FR-2 Question understanding and planning

| ID | Requirement | Status |
|---|---|---|
| FR-2.1 | Accept free-text questions in English | ✅ |
| FR-2.2 | Before executing, show a short plan (2–6 checks and why) | ✅ (prompted; shown as the first step) |
| FR-2.3 | Resolve ambiguous time references to the most recent matching period and state the assumption | ✅ (prompted; scored indirectly) |
| FR-2.4 | Optional per-dataset metric definitions ("revenue = sum(revenue) where status ≠ cancelled") injected into context | ⬜ |

### FR-3 Execution

| ID | Requirement | Status |
|---|---|---|
| FR-3.1 | `run_sql`: run one read-only DuckDB SELECT and return a result id (q1, q2…), row count and up to 50 rows | ✅ |
| FR-3.2 | `run_python`: run pandas/numpy code on named earlier results in the sandbox and return stdout | ✅ |
| FR-3.3 | Errors (SQL binder or syntax errors, Python tracebacks, timeouts) go back to the agent as error results so it can fix and retry | ✅ |
| FR-3.4 | All results kept server-side for the session (up to 10,000 rows each) for charts, grounding and display | ✅ |

### FR-4 Investigation

| ID | Requirement | Status |
|---|---|---|
| FR-4.1 | When a segment stands out, the agent drills one or more levels deeper without being asked | ✅ (prompted; scored by "why" rubrics) |
| FR-4.2 | For "why" questions, separate volume, price/mix and operational effects and quantify each driver's contribution | ✅ (prompted) |

### FR-5 Charts

| ID | Requirement | Status |
|---|---|---|
| FR-5.1 | `create_chart` builds bar, horizontal bar, line, area, scatter or pie charts **from a stored query result**; the agent cannot supply data points directly | ✅ |
| FR-5.2 | Validate that the columns exist and that the result has ≤ 500 points | ✅ |
| FR-5.3 | Chart titles say what is plotted; the takeaway lives in the report text. Charts use a colourblind-validated categorical palette, a legend for 2+ series, hover tooltips and a table view | ✅ |
| FR-5.4 | Export the conversation as a self-contained HTML file (charts as inline SVG, SQL appendix) | ✅ |
| FR-5.5 | Export charts as PNG and reports as PDF | ⬜ (HTML reports print to PDF from the browser) |

### FR-6 Report

| ID | Requirement | Status |
|---|---|---|
| FR-6.1 | The agent finishes with `submit_report`: `answerable`, `headline`, `drivers[{finding, evidence[]}]`, `caveats[]`, `next_questions[]`, `chart_ids[]` (schema enforced with strict tool use) | ✅ |
| FR-6.2 | If the data cannot answer the question, `answerable=false` and the headline explains what data is missing | ✅ |
| FR-6.3 | Each driver cites the result ids that support it | ✅ |
| FR-6.4 | **Grounding check:** every number in the headline, drivers and caveats must match a value the agent was shown, at the precision it is displayed with. Ungrounded numbers are listed in a warning | ✅ |
| FR-6.5 | Suggested next questions are clickable and start a follow-up | ✅ |
| FR-6.6 | Open requests ("analyse this dataset") get an overview report: coverage, main measures, trends, segments, outliers, data quality, in `details` sections | ✅ (prompted) |

### FR-10 Agent-written HTML reports

| ID | Requirement | Status |
|---|---|---|
| FR-10.1 | When the user asks for an HTML / downloadable / shareable report, the agent writes the whole document with its own design (`create_html_report`) | ✅ |
| FR-10.2 | Charts and tables enter only through `{{chart:cN}}` / `{{table:qN}}` placeholders filled from stored results; the model cannot type chart data | ✅ |
| FR-10.3 | Charts are themeable from the report's CSS (`--series-1..6`, `--chart-grid`, `--chart-text`, `--chart-bg`) | ✅ |
| FR-10.4 | The user can ask for changes in plain words; the agent revises the document (`revises`, `read_html_report`) and earlier versions stay available | ✅ |
| FR-10.5 | Numbers in the report text are checked like report numbers; misses are sent back to the agent to fix | ✅ |
| FR-10.6 | HTML is sanitised (no scripts, handlers, frames, forms, external loads), served with a script-blocking CSP and previewed in a sandboxed iframe | ✅ |

### FR-7 Conversation

| ID | Requirement | Status |
|---|---|---|
| FR-7.1 | Follow-up questions continue with full prior context: plan, queries and results | ✅ |
| FR-7.2 | "New chat" starts a fresh conversation on the same data (uploads are copied, so deleting one keeps the other) | ✅ |
| FR-7.4 | Conversations are saved (LangGraph SQLite checkpointer) and listed; reopening restores the model's history, saved results (re-run from their SQL), charts and reports | ✅ |
| FR-7.5 | Delete one conversation or all: removes its checkpoints, list entry and uploaded files | ✅ |
| FR-7.3 | Long sessions stay within context limits (server-side compaction or summarisation) | ⬜ |

### FR-9 Model providers

| ID | Requirement | Status |
|---|---|---|
| FR-9.1 | Support Claude, Gemini and Sarvam AI through one provider interface; adding a provider needs no change to the agent loop | ✅ |
| FR-9.2 | Choose the provider per conversation in the UI; switching continues the conversation: the new model gets a recap and the saved result ids (native histories are provider-specific) | ✅ |
| FR-9.3 | Keys come only from server environment variables; the UI shows which providers have a key, never the key | ✅ |
| FR-9.4 | Validate every tool call's arguments against its schema before running it; invalid JSON or arguments go back to the model as an error | ✅ |
| FR-9.5 | Meter cost per provider in its own currency (USD for Claude/Gemini, INR for Sarvam) | ✅ |
| FR-9.6 | Eval runs per provider (`--provider`) and the README reports each provider's score | 🟡 (runner ✅, results pending) |
| FR-9.7 | Per-user API keys entered in the UI, stored encrypted | ⬜ |

### FR-8 Accounts, persistence and sharing (phase 2)

| ID | Requirement | Status |
|---|---|---|
| FR-8.1 | User sign-in (SSO/OIDC); datasets and conversations are private to their owner | ⬜ |
| FR-8.2 | Persist sessions (dataset reference, messages, results, charts) and restore them | ✅ single-user, local SQLite (multi-user store ⬜) |
| FR-8.3 | Share a read-only report link | ⬜ |
| FR-8.4 | Delete a dataset and all derived artefacts on request | ✅ per conversation |

---

## 6. Guardrails

| ID | Guardrail | Mechanism | Status |
|---|---|---|---|
| GR-1 | Read-only data | AST guard: one statement, SELECT/CTE/set operations only; no DDL, DML, COPY, ATTACH, PRAGMA, SET or INSTALL; file and network functions denied; table allowlist. **Plus** DuckDB external access disabled and configuration locked after load | ✅ tested (24 cases) |
| GR-2 | Sandboxed code | Separate process; `python -I`; empty environment (no API keys); scratch cwd; CPU and memory rlimits; wall-clock timeout (30 s); permanent audit hook blocking sockets, subprocess, exec/spawn, file writes, directory listing, reads outside the interpreter, and dangerous imports | ✅ tested; OS isolation ⬜ |
| GR-3 | Step limit | At most 15 analysis tool calls per question (configurable). Further calls are refused with an instruction to submit the report; hard stop two turns later | ✅ tested |
| GR-4 | Show the work | Every plan, reasoning summary, query, result table, Python output, error and chart is shown in a collapsible trace | ✅ |
| GR-5 | Grounded numbers | FR-6.4, scored in the eval | ✅ tested |
| GR-6 | Admit limits | `answerable=false` path; scored by 9 unanswerable eval questions | ✅ |
| GR-7 | Bounded context | ≤ 50 rows and ≤ 6,000 characters per tool result reach the model | ✅ |
| GR-8 | Model refusals | Refusals and safety stops from every provider are shown, not retried silently; Claude uses its server-side fallback model | ✅ |
| GR-9 | Per-user rate and spend limits | Requests per minute and dollars per day per user | ⬜ |

---

## 7. Non-functional requirements

### Security (NFR-SEC)
1. Secrets come only from the environment or a secret manager; never from code, logs or the sandbox. ✅ (sandbox env is empty)
2. All model-generated SQL passes GR-1; all model-generated Python passes GR-2. ✅
3. **Production:** the sandbox runs in a separate container or microVM (gVisor/Firecracker): `--network none`, read-only root filesystem, non-root user, seccomp profile, memory and pids cgroup limits. ⬜
4. Uploaded files are stored encrypted at rest and deleted after the retention period (default 7 days). ⬜
5. Authentication and per-tenant isolation (FR-8.1); one DuckDB instance per session, never shared. 🟡 (per-session instance ✅, auth ⬜)
6. Dependency scanning and pinned versions in CI. ⬜

### Privacy (NFR-PRIV)
1. Only aggregated query results (capped rows) are sent to the LLM, never the raw file. ✅
2. The UI discloses that results are processed by a third-party model provider, and shows which one is selected. 🟡
3. PII detection and opt-out (FR-1.6). ⬜

### Performance (NFR-PERF)
1. Load and profile a 50 MB CSV in ≤ 5 s on a 2-vCPU instance. 🟡 (≈1 s for the 10 MB demo files)
2. SQL timeout 20 s, Python timeout 30 s per call. ✅
3. Median end-to-end question ≤ 90 s; p95 ≤ 180 s. ⬜ (measure in eval)
4. Steps stream to the UI as they happen (no blank wait). ✅

### Cost (NFR-COST)
1. Cost is metered per question from API usage and shown in the UI and eval. ✅
2. The system prompt (role, schema, profile) and the growing conversation are prompt-cached. ✅
3. Median cost per question ≤ $0.25 at default settings. ⬜ (measure in eval)
4. Model and reasoning effort are configurable per deployment (`ANALYST_MODEL`, `ANALYST_EFFORT`). ✅

### Reliability (NFR-REL)
1. API calls retry transient errors (SDK retries, 2 by default); persistent failures show a readable error, never a stack trace. ✅
2. One failing eval question never aborts the run. ✅
3. A crashed or timed-out sandbox never takes down the app process. ✅

### Observability (NFR-OBS)
1. Every run records events (plan, calls, results, errors), token usage, cost, steps and stop reason. ✅ (in memory and in eval traces)
2. **Production:** structured logs and OpenTelemetry traces per question; dashboards for accuracy proxies (grounding pass rate, step-limit hits, refusal rate), latency and cost. ⬜

### Maintainability (NFR-MAINT)
1. Unit tests for guardrails, grounding, the agent loop and the HTTP API run offline (fake LLM client) in under 30 s; the frontend typechecks. ✅
2. CI runs the tests on every push, and a 15-question eval smoke subset nightly. ⬜

### Accessibility (NFR-A11Y)
1. Every chart has a table view and a legend for 2+ series, so colour is never the only carrier of meaning; the palette passes colour-blind separation checks; the UI is keyboard-reachable with visible focus. 🟡 (screen-reader audit pending)

---

## 8. Architecture

```
 React + Vite + Tailwind UI ── conversations list · profile · live trace · report · HTML report preview
        │ REST + SSE
 FastAPI (server.py) ── ConversationManager (conversations.py)
        │                 ├─ var/conversations.sqlite   list: title, dataset, files, provider
        │                 ├─ var/checkpoints.sqlite     LangGraph SqliteSaver, one thread per conversation
        │                 └─ var/uploads/<id>/          uploaded files
        ▼
 LangGraph StateGraph (graph.py)
   START → start_turn → call_model ⇄ run_tools → finalize → END
            │ restore      │ Claude / Gemini / Sarvam    │ run_sql → sql_guard → DuckDB (locked)
            │ history,     │ (native histories)          │ run_python → sandbox process
            │ results      │                             │ create_chart (from qN)
                                                         │ create_html_report → placeholders, grounding
                                                         │ submit_report → grounding → report
```

**Key choices**

| Decision | Choice | Rationale |
|---|---|---|
| Query engine | DuckDB in-memory, one per dataset session | Fast analytics on CSVs, no server, SQL that LLMs write well; external access can be switched off |
| SQL safety | sqlglot AST guard plus DuckDB lockdown | Parser-based, not regex; defence in depth |
| Agent loop | LangGraph `StateGraph` with explicit nodes (start_turn, call_model, run_tools, finalize) over our own provider adapters | Explicit control flow (step limit, retries, early finish), per-step streaming to the UI, and checkpointed conversations (one thread each) for free. Provider adapters stay ours rather than LangChain chat models, so thinking blocks, thought signatures, strict tools and cost metering keep working exactly |
| Persistence | LangGraph `SqliteSaver` (checkpoint once per question, `durability="exit"`) + a small SQLite list table; query results stored as SQL and re-run on reopen | Survives restarts with no extra services; small checkpoints. Production swaps in the Postgres checkpointer |
| Model | Pluggable providers: Claude (`claude-opus-5-5`, default), Gemini (`gemini-4-carbon`), Sarvam AI (`sarvam-105b`). Each adapter keeps its native history (thinking blocks, thought signatures, OpenAI-style tool messages); the loop, guardrails and grounding are shared | Lets users choose on cost, data-residency (Sarvam is India-hosted) or accuracy, and lets the eval compare providers on identical questions |
| Final answer | A `submit_report` tool with a strict JSON schema | A structured report makes grounding, citations, UI rendering and eval scoring reliable |
| Charts | Spec referencing a stored result, rendered with Recharts in the UI and as inline SVG in HTML reports | The model cannot invent chart data |
| HTML reports | Written by the agent; data enters via placeholders; sanitised + CSP + sandboxed preview | Users get a designed, customisable document while numbers stay grounded and prompt-injected scripts can't run |
| UI | React + Vite + Tailwind CSS SPA, Recharts for charts, talking to a FastAPI backend that streams each agent step as Server-Sent Events | A polished, responsive UI with a live trace; the API layer is the same one a production deployment needs. Production adds a shared session store so API instances scale horizontally |

**Production deployment target (phase 2):** the FastAPI service made stateless · session store in Postgres · file store in S3 (encrypted) · sandbox worker pool (containers, no network) · Redis queue for long runs · OpenTelemetry → observability backend · secrets in a cloud secret manager.

---

## 9. Evaluation

### 9.1 Dataset
- 3 demo datasets × 30 questions = **90 questions** in `eval/questions.csv`.
- Mix per dataset: 10 easy lookups, 14 medium (comparisons, rates, shares, rankings), 3 "why" and 3 unanswerable.
- Ground truth is computed by **hand-written SQL** stored next to each question (`ground_truth_sql`), never by the agent. It is regenerated with the data (`make data`).

### 9.2 Answer scoring
| Type | Correct if |
|---|---|
| number | the report contains a number within the tolerance (default ±1% relative; exact for counts) |
| percent | the report contains a percentage within ±0.5 pp (or the stated tolerance) |
| category / month | the expected value (or an accepted spelling) appears in the report |
| why | every keyword group (e.g. *Midwest*; *Hydraulic*; *cancel/supply/shortage*) appears |
| unanswerable | `answerable=false` |

### 9.3 Reasoning scoring
**Correct reasoning** = correct answer **and** every report number grounded **and** every driver cites evidence **and** the run finished normally (no step-limit stop, refusal or API error). Also recorded: steps, LLM calls, seconds, cost, stop reason, and a full trace per question.

### 9.4 Release gates
A change ships only if, on the full 90-question run:
- correct answer is ≥ 85% overall, ≥ 75% on "why", ≥ 90% on unanswerable;
- no slice regresses by more than 5 points against the last accepted run;
- the grounding pass rate is ≥ 95%;
- median cost and latency stay within NFR-COST and NFR-PERF.

### 9.5 Planned improvements
| ID | Item | Status |
|---|---|---|
| EV-1 | Runner with parallel workers, per-question traces, summary by dataset, type and difficulty | ✅ |
| EV-2 | First full baseline run, results published in README | ⬜ (needs API credentials) |
| EV-3 | Repeat each question 3× to measure variance | ⬜ |
| EV-4 | Adversarial set: prompt-injection cells, destructive-SQL requests, sandbox-escape requests | ⬜ |
| EV-5 | Messy-data set: wrong types, duplicates, mixed date formats | ⬜ |
| EV-6 | LLM-as-judge rubric for "why" answers (a cheaper model as judge), calibrated against hand labels | ⬜ |

---

## 10. Delivery plan

| Phase | Scope | Exit criteria |
|---|---|---|
| **1. MVP (this repo)** | Everything marked ✅: datasets, agent, guardrails, UI, eval harness, offline tests | Tests green ✅; first eval baseline recorded (EV-2) |
| **2. Hardening** | Container sandbox (NFR-SEC-3), PII scan, rate and spend limits, OpenTelemetry, CI with nightly eval smoke run, adversarial and messy-data evals | Release gates met; security review passed |
| **3. Multi-user** | Auth, persistent sessions, sharing, retention and deletion on the existing FastAPI + React stack | Load test: 50 concurrent sessions, p95 within NFR-PERF |
| **4. Extensions** | Excel/Parquet, semantic layer (metric definitions), report export, database connectors (read-only roles) | Per-feature eval questions added and passing |

---

## 11. Open questions

1. **Hosting target** for the public demo: local only, a single container (`make serve`), or a managed container platform? This decides when NFR-SEC-3 becomes mandatory. It is mandatory before any public upload is allowed.
2. **Default provider and budget:** which provider (Claude, Gemini or Sarvam AI) should the public demo default to, and at what reasoning effort, once the per-provider eval shows where accuracy holds?
3. **Public uploads:** allow arbitrary public uploads in the hosted demo, or restrict it to the three demo datasets?

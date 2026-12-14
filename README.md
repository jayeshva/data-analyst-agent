# AI Data Analyst

An AI agent, built on LangGraph, that works like a data analyst on almost any tabular data. Upload a CSV, Excel workbook, JSON, Parquet, SQLite or XML file and ask a question in plain English, such as *"Why did revenue drop in Q3?"* or *"Analyse this and give me an HTML report"*. The agent plans the analysis, writes and runs its own SQL and Python, fixes its own errors, digs into whatever stands out, and returns charts with a report. Ask for an HTML report and it designs one itself, which you can then restyle in plain words. Conversations are saved, so you can reopen, continue or delete them.

Every step (plan, query, result) is shown, and **every number in the report is automatically checked against the query results it came from**.

> Requirements and design: [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md) · Demo data: [data/README.md](data/README.md)

## What it does

1. **Profile.** On upload it reports rows, types, missing values and date ranges, without calling the LLM: *"47,962 rows from 2024-01-01 to 2025-09-30; 5 regions; 320 parts."*
2. **Plan.** It breaks the question into checks: Q3 vs Q2, split by region, category, volume and price, then delivery problems.
3. **Execute.** It runs read-only SQL (DuckDB). When a query fails, it reads the error and fixes the query.
4. **Investigate.** It drills down on its own: *"Midwest accounts for 68% of the drop. Checking which categories..."*
5. **Report.** A headline answer, drivers with numbers and cited evidence, caveats, 2–4 charts and suggested next questions.
6. **Follow up.** *"Was it a supply problem or a demand problem?"* continues with full context, even after a restart.
7. **HTML reports.** *"Create a shareable HTML report"*: the agent writes the whole document with its own design. Charts and tables are placed as `{{chart:c1}}` / `{{table:q3}}` placeholders and filled from stored query results, so no number in them is typed by the model. *"Make it dark"*, *"use our brand colours #0a3d62"*, *"add a table of top customers"* → it revises the report (`r2`, `r3`, ...).

## Any data, any structure

| Source | How it is loaded |
|---|---|
| CSV / TSV / TXT / PSV (also `.gz`) | DuckDB's sniffer (any delimiter, quoting, dates); a pandas fallback for odd encodings or broken rows |
| Excel `.xlsx` `.xlsm` `.xls` | One table per non-empty sheet; title rows above the header are detected and skipped |
| JSON | Arrays of records, nested objects (flattened: `customer.address.city` → `customer_address_city`), or several record lists in one document (one table each); lists inside cells kept as JSON text |
| JSON Lines, Parquet, Feather/Arrow | Read directly |
| SQLite `.db` / `.sqlite` | Every table and view |
| XML | Repeated elements as rows |

Column names are cleaned to snake_case (the original header is kept in the profile and shown to the model), and text columns that hold numbers (`$1,234`, `12%`, `(300)`) or dates are converted. Codes with leading zeros, such as zip codes, stay text. Several files become several tables the agent can join.

## Architecture

```
React UI ──SSE──▶ FastAPI ──▶ ConversationManager ──▶ LangGraph graph (one thread per conversation)
                                   │                     START → start_turn → call_model ⇄ run_tools → finalize → END
                                   │                                              │            │
                                   │                         Claude / Gemini / Sarvam      DuckDB (read-only SQL)
                                   │                                                       sandboxed Python, charts,
                                   ▼                                                       HTML reports
                     var/conversations.sqlite · var/checkpoints.sqlite (LangGraph SqliteSaver) · var/uploads/
```

- **Graph** ([src/analyst/graph.py](src/analyst/graph.py)): explicit nodes and edges for the plan → tool → model loop, step limit and early finish; every step streams to the UI through LangGraph's custom stream writer.
- **Memory:** each conversation is a LangGraph thread. Its checkpoint holds the model's native history, query ids and SQL (results are re-created on reopen), charts, HTML reports, the rendered turns and costs. Deleting a conversation deletes the thread, its row and its uploaded files.
- **Switching model mid-conversation:** histories are provider-specific, so the new model gets a recap of the conversation plus the saved query ids; earlier results and charts stay usable.

## Model providers

The agent runs on any of three providers; pick one in the sidebar (switching continues the conversation from a recap) or set `ANALYST_PROVIDER`.

| Provider | Default model | Key in `.env` | Notes |
|---|---|---|---|
| Claude (Anthropic) | `claude-opus-5-5` | `ant auth login` or `ANTHROPIC_API_KEY` | Strict tool schemas, prompt caching, refusal fallback |
| Gemini (Google) | `gemini-4-carbon` | `GEMINI_API_KEY`, or Vertex AI: `GOOGLE_GENAI_USE_VERTEXAI=true` + `GOOGLE_CLOUD_PROJECT` | Thought signatures are sent back unchanged, as the API requires |
| Sarvam AI | `sarvam-105b` | `SARVAM_API_KEY` | Costs shown in ₹; reasoning counts toward `SARVAM_MAX_TOKENS` |

Each provider keeps the conversation in its own native format ([src/analyst/llm/](src/analyst/llm/)); the agent loop, guardrails, grounding check and eval are shared. Tool arguments are validated against the schema before any tool runs, since only Claude enforces schemas server-side. Compare providers on the same eval: `.venv/bin/python eval/run_eval.py --provider gemini`.

If Claude Code warns that its own `/login` is expiring or has ended, run `/login` before `ant auth login`, or Claude Code can switch to that sign-in without asking (it then bills your Console organization).

## Interface

A light, calm web UI (React, Vite, Tailwind CSS, Recharts):

- **Live trace.** Each step streams in as it happens: the plan, reasoning summaries, the SQL with its result table, Python and its output, and errors the agent then fixes.
- **Report card.** A headline, numbered drivers with evidence chips (click `q3` to jump to the query behind a finding), 2–4 charts each with a table view, caveats, a grounding badge, and steps, time and cost.
- **Conversations.** Every conversation is saved and listed in the sidebar; reopen, continue, start a new chat on the same data, export it as HTML, or delete it (or all of them).
- **HTML reports.** The agent's report previews in a sandboxed frame with Open and Download buttons, plus links to earlier versions.
- **Follow-ups.** Suggested next questions are one click; the conversation keeps its context.
- **Profile.** Row counts, date range, missing values, a column table and a data preview as soon as data loads.
- **Charts.** A colour-blind-checked categorical palette, a legend for 2+ series, hover tooltips.

## Guardrails

| Guardrail | How |
|---|---|
| Read-only data | SQL is parsed (sqlglot) and must be one SELECT over known tables; DDL, DML, `COPY`, `ATTACH`, `PRAGMA` and file/network functions are rejected. DuckDB also runs with external access off and its config locked |
| Sandboxed Python | Separate process, no inherited env (no API keys), CPU, memory and time limits, and an audit hook that blocks network, subprocesses, file writes and file reads |
| Step limit | 15 tool calls per question; then the agent must submit what it has |
| Show the work | Plan, reasoning summary, every query, result table, error and chart are shown |
| Grounded numbers | Each number in the report is matched, at its displayed precision, against values the agent was shown; anything else is flagged |
| Admit limits | The report has an `answerable` flag; the agent says what data is missing |
| Safe HTML | Agent-written HTML is sanitised (no scripts, event handlers, frames, forms or external loads), served with a script-blocking Content-Security-Policy, and previewed in a sandboxed iframe. Numbers in its text are checked like report numbers and reported back to the agent |

## Quick start

Needs Python 3.12 (via [uv](https://docs.astral.sh/uv/)) and Node 20+.

```bash
make setup                 # Python venv + web dependencies
cp .env.example .env       # add keys for the providers you'll use (see below)
make dev                   # API on :8000 + web UI on http://localhost:5173
```

The same commands work through npm from the project root: `npm run dev` (both), `npm run api`, `npm run web`, `npm run build`.

For a single-process deployment: `make build && make serve` (API and built UI on :8000).

Other commands:

```bash
make test                  # offline tests (guardrails, grounding, agent loop, API) + frontend typecheck
make data                  # regenerate the 3 demo datasets and the eval ground truth
make eval                  # run all 90 eval questions on the default provider (costs money)
.venv/bin/python eval/run_eval.py --ids P25,S25,E26 --workers 3   # a few "why" questions
```

## Run with Docker (one command)

```bash
cp .env.example .env        # add at least one provider key (or the Vertex AI settings)
docker compose up --build   # or: make docker / npm run docker
```

Open http://localhost:8000. The image builds the web app and serves it with the API from one
container. Conversations, checkpoints and uploads live in the `analyst-data` volume, so they
survive restarts and rebuilds (`docker compose down -v` deletes them).

- **Gemini on Vertex AI:** run `gcloud auth application-default login` on your machine first;
  compose mounts `~/.config/gcloud` read-only so the container can sign in. A service-account
  key works too: mount the file and point `GOOGLE_APPLICATION_CREDENTIALS` at its path *inside*
  the container.
- **Another port:** `PORT=9000 docker compose up --build`.

## Host it (Render)

Netlify and Vercel run short serverless functions, which can't hold a multi-minute streamed
analysis or keep files, so use a host that runs the container. `render.yaml` is a Render Blueprint:

1. Push the repository to GitHub.
2. In Render: **New -> Blueprint**, pick the repository, and fill in the secrets it asks for:
   **`ANALYST_PASSWORD`** (the sign-in password) and at least one provider key.

Render builds the Dockerfile, attaches a 1 GB disk at `/data` for conversations, and redeploys
on every push. Keep it to one instance (conversations live on that disk). For Gemini on Vertex
AI, upload a service-account key as a Secret File named `gcp-key.json` and set
`GOOGLE_GENAI_USE_VERTEXAI=true` and `GOOGLE_CLOUD_PROJECT`, or use `VERTEX_API_KEY`.

**Sign-in:** with `ANALYST_PASSWORD` set, the app shows a password screen and every API route
needs the session cookie (HttpOnly, signed, 14 days; changing the password signs everyone out).
Five wrong passwords from one address lock it out for 10 minutes. Without it the app is open,
which is fine on your own machine and not on a public URL.

## Demo datasets

Three synthetic datasets, each with a **planted root cause**, so the eval can check that the agent finds the real driver:

| Dataset | Question to try | Planted answer |
|---|---|---|
| `parts_sales.csv`: equipment parts orders | *Why did revenue drop in Q3?* | Midwest Hydraulics: Chicago DC stock shortage, so cancellations and late deliveries (supply, not demand) |
| `saas_subscriptions.csv`: B2B SaaS account-months | *Why did churn go up in spring 2025?* | Starter price rose from $29 to $39 per seat in March 2025 |
| `ecommerce_orders.csv`: online retailer order lines | *Why did Apparel net revenue fall in 2025?* | Supplier Northwind Textiles: size/fit returns jumped to about 63% |

## Evaluation

`eval/questions.csv` holds 90 questions (30 per dataset): easy lookups, comparisons and rates, "why" questions and questions the data cannot answer. Each expected answer comes from **hand-written SQL** stored next to the question.

Each run scores **correct answer** and **correct reasoning** (correct answer, all numbers grounded, evidence cited, finished within limits), plus steps, time and cost. Results go to `eval/results/<timestamp>/`.

**Results:** _no full run recorded yet. Run `make eval` and paste the summary table from `summary.md` here, for example "answered X of 90 questions correctly"._

## Project layout

```
web/                          React + Vite + Tailwind UI: upload, profile, chat, live step trace, report, charts
src/analyst/server.py         FastAPI: sessions, uploads, and Server-Sent Events streaming each agent step
src/analyst/agent.py          provider-neutral tool-use loop, step limit, cost meter, grounding
src/analyst/llm/              Claude, Gemini and Sarvam AI adapters + provider registry
src/analyst/tools.py          run_sql / run_python / create_chart / submit_report
src/analyst/datastore.py      DuckDB loading, locked config, profiling
src/analyst/sql_guard.py      AST-based read-only SQL guard
src/analyst/sandbox*.py       restricted Python subprocess
src/analyst/grounding.py      number extraction and evidence matching
src/analyst/evaluation.py     eval scoring rules
scripts/                      dataset generator, eval ground-truth builder
eval/                         questions.csv, run_eval.py, results/
tests/                        offline tests
docs/REQUIREMENTS.md          project analysis and production requirements
```

## Configuration

Set these as environment variables or in `.env` (see `.env.example`): `ANALYST_PROVIDER`, per-provider model, reasoning effort and token limits, `ANALYST_MAX_TOOL_CALLS` (30, a ceiling: each question gets a budget sized to it, and reasoning effort is chosen per question up to the configured level), SQL and Python timeouts, and how many rows the model sees per result.

## Limitations

- The Python sandbox uses process-level controls. Before allowing public uploads, run it in a container with no network (see REQUIREMENTS NFR-SEC-3).
- Sessions live in server memory with no auth or persistence (phase 3 in the requirements).
- "Why" answers are scored by keyword rubric; an LLM-judge scorer is planned.

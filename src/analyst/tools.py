"""Tool schemas exposed to the model (any provider) and their server-side implementations."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from datetime import datetime, timezone

from .charts import CHART_TYPES, ChartSpec
from .config import SETTINGS
from .datastore import DataStore, QueryError
from .grounding import check_grounding
from .html_report import placeholders, visible_text
from .llm.base import ToolSpec
from .sandbox import run_python


def _spec(name: str, description: str, properties: dict, required: list[str] | None = None) -> ToolSpec:
    return ToolSpec(name, description, {
        "type": "object",
        "properties": properties,
        "required": required if required is not None else list(properties),
        "additionalProperties": False,
    })


TOOLS: list[ToolSpec] = [
    _spec(
        "run_sql",
        "Run ONE read-only DuckDB SELECT query against the loaded tables. Returns a result id "
        "(q1, q2, ...), the row count and the first rows. Use SQL for all filtering, grouping and "
        "arithmetic so every number you report comes from a query. Write, DDL, PRAGMA and file "
        "functions are rejected. If the query fails, read the error, fix the query and retry.",
        {
            "purpose": {"type": "string", "description": "One short sentence: what this step checks and why."},
            "sql": {"type": "string", "description": "A single DuckDB SELECT statement (CTEs allowed)."},
        },
    ),
    _spec(
        "run_python",
        "Run Python (pandas as pd, numpy as np) on earlier query results when SQL is awkward: "
        "statistics, correlations, regressions, reshaping. Each result id you list is available as a "
        "DataFrame variable of the same name (e.g. q3). Print what you need; only stdout is returned. "
        "No internet, no file access, no installs, time-limited.",
        {
            "purpose": {"type": "string", "description": "One short sentence: what this step computes."},
            "result_ids": {"type": "array", "items": {"type": "string"},
                           "description": "Query result ids to load, e.g. [\"q2\", \"q5\"]."},
            "code": {"type": "string", "description": "Python code. Use print() for output."},
        },
    ),
    _spec(
        "create_chart",
        "Create a chart from an earlier query result (max 500 rows). Aggregate in SQL first so the "
        "result has exactly the columns to plot. Returns a chart id (c1, c2, ...) to cite in the report.",
        {
            "result_id": {"type": "string"},
            "chart_type": {"type": "string", "enum": list(CHART_TYPES)},
            "x": {"type": "string", "description": "Column for the x axis (or slice names for pie)."},
            "y": {"type": "array", "items": {"type": "string"}, "description": "One or more numeric columns."},
            "color": {"anyOf": [{"type": "string"}, {"type": "null"}], "description": "Optional column to split series by."},
            "title": {"type": "string", "description": "Says what is plotted, e.g. 'Revenue by region, Q2 vs Q3 2025'."},
            "y_label": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        },
    ),
    _spec(
        "submit_report",
        "Finish the analysis. Call this exactly once, as your last action. Every number in the report "
        "must appear in a query or Python result you received.",
        {
            "answerable": {"type": "boolean",
                           "description": "false if the data cannot answer the question (say why in headline)."},
            "headline": {"type": "string", "description": "The direct answer in one or two sentences, with numbers."},
            "drivers": {
                "type": "array",
                "description": "Main findings, most important first (0-5).",
                "items": {
                    "type": "object",
                    "properties": {
                        "finding": {"type": "string"},
                        "evidence": {"type": "array", "items": {"type": "string"},
                                     "description": "Result ids that support this finding."},
                    },
                    "required": ["finding", "evidence"],
                    "additionalProperties": False,
                },
            },
            "caveats": {"type": "array", "items": {"type": "string"},
                        "description": "Data quality issues, assumptions, definitions used."},
            "next_questions": {"type": "array", "items": {"type": "string"},
                               "description": "2-3 useful follow-up questions."},
            "chart_ids": {"type": "array", "items": {"type": "string"}, "description": "2-4 chart ids to show."},
            "title": {"type": "string",
                      "description": "Optional short report title, e.g. 'Q3 2025 revenue decline'."},
            "details": {"type": "string",
                        "description": "Optional longer markdown body (sections with ## headings, bullet lists, "
                                       "small markdown tables) for detailed, overview or HTML reports. Same "
                                       "number rules as the headline."},
            "chat_title": {"type": "string",
                           "description": "Only on the first answer of a conversation: a 2-6 word name for the "
                                          "whole conversation, naming the topic rather than repeating the "
                                          "question, e.g. 'SaaS churn by plan' or 'Retail sales overview'."},
            "html_report_id": {"type": "string",
                               "description": "Optional: the id (r1, r2, ...) of the HTML report you created for "
                                              "this answer with create_html_report."},
        },
        required=["answerable", "headline", "drivers", "caveats", "next_questions", "chart_ids"],
    ),
    _spec(
        "create_html_report",
        "Write a complete, self-contained HTML report with your own design, when the user asks for an HTML, "
        "downloadable, printable or shareable report, or asks to change one (then send the full revised "
        "document; use read_html_report first if you no longer have it). Rules: one HTML document with all CSS "
        "in a <style> tag; no JavaScript, no external fonts, images, stylesheets or links to load (they are "
        "stripped). Never type data values into charts or tables yourself: place {{chart:c1}} for a chart made "
        "with create_chart, and {{table:q3}} (optionally {{table:q3 limit=20}}) for a query result; the app "
        "fills them from the data. Charts are SVG you can theme with CSS variables on :root or a wrapper: "
        "--series-1 ... --series-6 (series colours), --chart-grid, --chart-text, --chart-text-strong, "
        "--chart-bg. Placeholders render inside <div class=\"ai-chart\"> / <div class=\"ai-table\"> (style "
        "table, th, td yourself). Every number in your text must come from a result you received; numbers "
        "that don't are reported back to you. Returns a report id (r1, r2, ...).",
        {
            "title": {"type": "string", "description": "Report title (also the file name)."},
            "html": {"type": "string", "description": "The full HTML document."},
            "revises": {"type": "string", "description": "Optional: id of the report this one replaces."},
        },
        required=["title", "html"],
    ),
    _spec(
        "read_html_report",
        "Return the HTML source of a report you created earlier (with its placeholders), so you can revise it.",
        {"report_id": {"type": "string", "description": "e.g. r1"}},
    ),
]


_SPECS = {t.name: t for t in TOOLS}

_TYPES = {"string": str, "boolean": bool, "array": list, "object": dict, "null": type(None),
          "number": (int, float), "integer": int}


def validate(schema: dict, value, path: str = "") -> str | None:
    """Minimal JSON Schema check for the subset our tool schemas use."""
    if "anyOf" in schema:
        if all(validate(s, value, path) for s in schema["anyOf"]):
            return f"{path or 'value'} has the wrong type"
        return None
    t = schema.get("type")
    if t and not isinstance(value, _TYPES[t]) or (t == "string" and isinstance(value, bool)):
        return f"{path or 'value'} must be a {t}"
    if "enum" in schema and value not in schema["enum"]:
        return f"{path or 'value'} must be one of {schema['enum']}"
    if t == "object":
        missing = [k for k in schema.get("required", []) if k not in value]
        if missing:
            return f"missing {', '.join(missing)}"
        for k, v in value.items():
            sub = schema.get("properties", {}).get(k)
            if sub is None:
                if schema.get("additionalProperties") is False:
                    return f"unexpected field '{k}'"
                continue
            err = validate(sub, v, f"{path}.{k}" if path else k)
            if err:
                return err
    if t == "array" and "items" in schema:
        for i, item in enumerate(value):
            err = validate(schema["items"], item, f"{path}[{i}]")
            if err:
                return err
    return None


# ----------------------------------------------------------------------
@dataclass
class ToolOutcome:
    content: str
    is_error: bool = False
    artifact: Any = None  # QueryResult | PythonResult | ChartSpec | dict (report)


@dataclass
class HtmlReport:
    id: str
    title: str
    html: str  # as written by the model, placeholders included
    assets: dict  # "chart:c1" -> chart payload, "table:q2" -> frame, captured when the report was made
    created_at: str
    grounding: dict
    revises: str | None = None

    def to_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class ToolBox:
    store: DataStore
    charts: dict[str, ChartSpec] = field(default_factory=dict)
    python_outputs: list[str] = field(default_factory=list)
    html_reports: dict[str, dict] = field(default_factory=dict)
    evidence_texts: list[str] = field(default_factory=list)  # profile + question, for the number check

    def run(self, name: str, args: dict) -> ToolOutcome:
        spec = _SPECS.get(name)
        if spec is None:
            return ToolOutcome(f"Unknown tool '{name}'. Available: {', '.join(_SPECS)}.", is_error=True)
        problem = validate(spec.schema, args)
        if problem:  # Claude's strict mode prevents this; other providers may not
            return ToolOutcome(f"Invalid arguments for {name}: {problem}. Fix them and call the tool again.", is_error=True)
        try:
            if name == "run_sql":
                return self._sql(args)
            if name == "run_python":
                return self._python(args)
            if name == "create_chart":
                return self._chart(args)
            if name == "create_html_report":
                return self._html(args)
            if name == "read_html_report":
                rep = self.html_reports.get(args["report_id"])
                if rep is None:
                    return ToolOutcome(f"Unknown report id. Known: {list(self.html_reports) or 'none'}", is_error=True)
                src = rep["html"]
                return ToolOutcome(src if len(src) <= 60_000 else src[:60_000] + "\n<!-- truncated -->")
            return ToolOutcome("Report received.", artifact=args)  # submit_report
        except (KeyError, TypeError) as e:
            return ToolOutcome(f"Invalid arguments for {name}: {e}", is_error=True)

    # --------------------------------------------------------------
    def _sql(self, args: dict) -> ToolOutcome:
        try:
            res = self.store.run_select(args["sql"])
        except QueryError as e:
            return ToolOutcome(f"SQL error: {e}", is_error=True)
        more = " (more rows exist; aggregate or filter)" if res.truncated else ""
        shown = res.df.head(SETTINGS.rows_to_model)
        body = _frame_text(shown)
        head = f"{res.id}: {len(res.df) if not res.truncated else str(len(res.df)) + '+'} rows{more}, columns: {list(res.df.columns)}"
        if len(res.df) > len(shown):
            head += f"\nShowing first {len(shown)} rows."
        return ToolOutcome(_clip(f"{head}\n{body}"), artifact=res)

    def _python(self, args: dict) -> ToolOutcome:
        ids = args.get("result_ids") or []
        missing = [i for i in ids if i not in self.store.results]
        if missing:
            return ToolOutcome(f"Unknown result ids {missing}. Known: {list(self.store.results)}", is_error=True)
        frames = {i: self.store.results[i].df for i in ids}
        res = run_python(args["code"], frames)
        if not res.ok:
            return ToolOutcome(_clip(f"Python error:\n{res.error}\nstdout:\n{res.stdout}"), is_error=True, artifact=res)
        self.python_outputs.append(res.stdout)
        return ToolOutcome(_clip(res.stdout or "(no output; use print())"), artifact=res)

    def _chart(self, args: dict) -> ToolOutcome:
        rid = args["result_id"]
        if rid not in self.store.results:
            return ToolOutcome(f"Unknown result id {rid}. Known: {list(self.store.results)}", is_error=True)
        spec = ChartSpec(id=f"c{len(self.charts) + 1}", result_id=rid, chart_type=args["chart_type"],
                         x=args["x"], y=list(args["y"]), color=args.get("color"),
                         title=args["title"], y_label=args.get("y_label"))
        try:
            spec.validate(self.store.results[rid].df)
        except ValueError as e:
            return ToolOutcome(f"Chart error: {e}", is_error=True)
        self.charts[spec.id] = spec
        return ToolOutcome(f"{spec.id} created ({spec.chart_type} of {spec.y} by {spec.x} from {rid}).", artifact=spec)


    def _html(self, args: dict) -> ToolOutcome:
        from .payloads import chart_payload, frame_payload

        raw, title = args["html"], args["title"].strip() or "Report"
        if len(raw) > 400_000:
            return ToolOutcome("The HTML is too long (over 400,000 characters). Make it more compact.", is_error=True)
        refs = placeholders(raw)
        missing = [f"{k}:{i}" for k, i in refs
                   if (k == "chart" and i not in self.charts) or (k == "table" and i not in self.store.results)]
        if missing:
            return ToolOutcome(f"Unknown placeholders {missing}. Charts: {list(self.charts) or 'none'}; "
                               f"results: {list(self.store.results) or 'none'}. Create them first, then retry.",
                               is_error=True)
        assets = {}
        for k, i in refs:
            if k == "chart":
                assets[f"chart:{i}"] = chart_payload(self.charts[i], self.store)
            else:
                assets[f"table:{i}"] = frame_payload(self.store.results[i].df, limit=500)
        shown = [r.df.head(SETTINGS.rows_to_model) for r in self.store.results.values()]
        g = check_grounding(visible_text(raw), shown, [*self.evidence_texts, *self.python_outputs])
        rid = f"r{len(self.html_reports) + 1}"
        rep = HtmlReport(rid, title, raw, assets, datetime.now(timezone.utc).isoformat(timespec="seconds"),
                         {"ok": g.ok, "checked": [n.text for n in g.checked], "ungrounded": [n.text for n in g.ungrounded]},
                         args.get("revises"))
        self.html_reports[rid] = rep.to_dict()
        msg = (f"{rid} saved: '{title}', {len(raw):,} characters, {sum(k == 'chart' for k, _ in refs)} charts, "
               f"{sum(k == 'table' for k, _ in refs)} tables. The user can open and download it in the app.")
        if not g.ok:
            msg += (f" Warning: these numbers in the text do not appear in any result you received: "
                    f"{', '.join(n.text for n in g.ungrounded)}. Query them, or remove them and call "
                    f"create_html_report again with revises='{rid}'.")
        return ToolOutcome(msg, artifact=rep)


def _frame_text(df: pd.DataFrame) -> str:
    if df.empty:
        return "(no rows)"
    return df.to_csv(index=False, float_format=lambda v: f"{v:.6g}" if abs(v) < 1e6 else f"{v:.2f}")


def _clip(s: str) -> str:
    n = SETTINGS.chars_to_model
    return s if len(s) <= n else s[:n] + f"\n... [truncated {len(s) - n} characters]"

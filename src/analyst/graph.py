"""The analyst agent as a LangGraph state graph.

    START -> start_turn -> call_model -> run_tools -> call_model -> ... -> finalize -> END
                               |  ^________|               |
                               |___________________________|-> finalize (answer, limit, error)

Why LangGraph here:
- each conversation is a LangGraph *thread*: its state (the model's native history, saved
  query ids and SQL, charts, the rendered turns and costs) is persisted by a checkpointer, so a
  conversation survives restarts, can be reopened from the list and deleted as a unit;
- nodes stream every plan / query / result / chart to the UI through the custom stream
  writer as it happens;
- the control flow (step limit, retries, early finish) is explicit in the edges.

The model call itself goes through analyst.llm (Claude, Gemini or Sarvam), which keeps each
provider's history in its native format: thinking blocks and thought signatures must be sent
back exactly as returned. Live, non-serialisable objects (the DuckDB store, the provider client,
the toolbox) travel in the run *context*, not in the checkpointed state.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from .budget import PROVIDER_EFFORTS, plan as plan_budget
from langgraph.runtime import Runtime

from .config import Settings
from .datastore import DataStore
from .grounding import GroundingReport, check_grounding
from .llm import LLMError, LLMProvider, ToolCall, ToolResult
from .llm.base import USAGE_KEYS
from .payloads import artifact_payload, chart_payload, grounding_payload, spec_from_dict, spec_to_dict
from .prompts import carryover_text
from .tools import ToolBox


class AnalystState(TypedDict, total=False):
    # input for one question
    question: str
    turn_id: str
    # routing between nodes
    next: str
    # persisted conversation
    provider: str
    model: str
    history: list          # provider-native transcript (JSON-safe), replayed after a restart
    queries: list[dict]    # [{id, sql}] -> results q1, q2, ... are re-created on reopen
    charts: dict[str, dict]
    html_reports: dict[str, dict]  # r1, r2, ...: the agent's own HTML (with placeholders) + data assets
    python_outputs: list[str]
    turns: list[dict]      # what the UI shows: question + every event, per turn
    costs: dict[str, float]
    carryover: str         # recap handed to a newly switched-in model, used once


@dataclass
class RunScratch:
    """Per-question working state (not persisted)."""

    question: str
    turn_id: str
    started: float = field(default_factory=time.perf_counter)
    tool_calls: int = 0
    llm_calls: int = 0
    limit_turns: int = 0
    budget: int = 0           # tool calls for this question (budget.py); may be extended once
    extended: bool = False
    report_checks: int = 0    # times a report was sent back to fix untraced numbers
    usage: dict[str, int] = field(default_factory=dict)
    stop: str = "completed"  # completed | text_only | step_limit | refusal | api_error
    model_stop: str = ""
    pending: list[ToolCall] = field(default_factory=list)
    report: dict | None = None
    final_text: str = ""
    grounding: GroundingReport | None = None
    cost: float = 0.0
    events: list[dict] = field(default_factory=list)


@dataclass
class AgentContext:
    store: DataStore
    toolbox: ToolBox
    llm: LLMProvider
    settings: Settings
    profile_text: str
    synced: bool = False  # provider history / results restored from the checkpoint
    run: RunScratch | None = None
    writer: Callable[[Any], None] | None = None
    cancel: threading.Event = field(default_factory=threading.Event)  # set by the Stop button

    def stopped(self) -> bool:
        return self.cancel.is_set()

    def emit(self, kind: str, **data) -> dict:
        ev = {"kind": kind, **data}
        if self.run is not None:
            self.run.events.append(ev)
        if self.writer is not None:
            self.writer(ev)
        return ev

    def live(self, channel: str, text: str) -> None:
        """A streamed piece of the model's reasoning or text: sent to the UI, not saved. The full
        text is emitted (and saved) as a thinking/text event once the model call finishes.
        Raises Stopped when the user pressed Stop, which ends the streaming call early."""
        if self.cancel.is_set():
            raise Stopped()
        if self.writer is not None:
            self.writer({"kind": "delta", "channel": channel, "text": text})


class Stopped(Exception):
    """The user pressed Stop."""


def _stop(ctx: AgentContext) -> dict:
    ctx.run.stop = "stopped"
    ctx.emit("warning", message="Stopped by you. Ask a follow-up to continue from here.")
    return {"next": "finalize"}


def _ctx(runtime: Runtime) -> AgentContext:
    ctx: AgentContext = runtime.context
    ctx.writer = runtime.stream_writer
    return ctx


# ----------------------------------------------------------------------
# Nodes
# ----------------------------------------------------------------------
def start_turn(state: AnalystState, runtime: Runtime[AgentContext]) -> dict:
    ctx = _ctx(runtime)
    llm = ctx.llm
    carry = state.get("carryover") or ""
    if not ctx.synced:
        # First question since this conversation was (re)opened: restore results and charts,
        # then the model's own history if it was written by this same provider and model.
        ctx.store.replay(state.get("queries", []))
        ctx.toolbox.charts.update({k: spec_from_dict(v) for k, v in state.get("charts", {}).items()})
        ctx.toolbox.python_outputs[:] = state.get("python_outputs", [])
        ctx.toolbox.html_reports.update(state.get("html_reports", {}))
        history = state.get("history") or []
        same = state.get("provider") == llm.id and state.get("model") == llm.model
        restored = False
        if history and same:
            try:
                llm.load_history(history)
                restored = True
            except Exception:  # noqa: BLE001 - fall back to a text recap
                restored = False
        if not restored and state.get("turns") and not carry:
            carry = carryover_text(state["turns"], state.get("queries", []))
        ctx.synced = True

    ctx.run = RunScratch(question=state["question"], turn_id=state.get("turn_id") or uuid.uuid4().hex[:12])
    ctx.toolbox.evidence_texts = [state["question"], ctx.profile_text]

    # Size the work to the question: step budget and reasoning effort (configured values are ceilings).
    if not hasattr(llm, "base_effort"):
        llm.base_effort = llm.effort
    previous = next((e.get("type") for t in reversed(state.get("turns") or [])
                     for e in t.get("events", []) if e.get("kind") == "budget"), None)
    budget = plan_budget(state["question"], ctx.settings.max_tool_calls, llm.base_effort,
                         has_reports=bool(ctx.toolbox.html_reports), allowed_efforts=PROVIDER_EFFORTS.get(llm.id),
                         previous=previous)
    llm.effort = budget.effort
    ctx.run.budget = budget.steps
    ctx.emit("budget", **budget.to_dict())

    question = f"{state['question']}\n\n[Step budget for this question: up to {budget.steps} tool calls.]"
    llm.add_user_text(f"{carry}\n\nNew question: {question}" if carry else question)
    return {"next": "call_model", "carryover": ""}


def call_model(state: AnalystState, runtime: Runtime[AgentContext]) -> dict:
    ctx = _ctx(runtime)
    run, s = ctx.run, ctx.settings
    if ctx.stopped():
        return _stop(ctx)
    if run.llm_calls >= run.budget + 6:
        run.stop = "step_limit"
        ctx.emit("warning", message="Stopped: too many model turns.")
        return {"next": "finalize"}
    try:
        turn = ctx.llm.complete(on_delta=ctx.live)
    except Stopped:
        # the call was cut off mid-stream: nothing was added to the model's history
        return _stop(ctx)
    except LLMError as e:
        run.stop = "api_error"
        ctx.emit("error", message=str(e))
        return {"next": "finalize"}

    run.llm_calls += 1
    for k in USAGE_KEYS:
        run.usage[k] = run.usage.get(k, 0) + turn.usage.get(k, 0)
    for t in turn.thinking:
        ctx.emit("thinking", text=t)
    for t in turn.texts:
        run.final_text = t
        ctx.emit("text", text=t)
    for n in turn.notices:
        ctx.emit("warning", message=n)

    if turn.stop == "refusal":
        run.stop = "refusal"
        ctx.emit("error", message=turn.refusal_reason or "The model declined this request.")
        return {"next": "finalize"}
    if turn.stop == "retry":  # the provider asked the model to redo a malformed call
        return {"next": "call_model"}
    if not turn.tool_calls:
        if turn.stop == "max_tokens":
            ctx.emit("warning", message="The response hit the output limit and may be cut off.")
        run.stop = "text_only"
        return {"next": "finalize"}
    run.pending = list(turn.tool_calls)
    run.model_stop = turn.stop
    return {"next": "run_tools"}


def run_tools(state: AnalystState, runtime: Runtime[AgentContext]) -> dict:
    ctx = _ctx(runtime)
    run, s = ctx.run, ctx.settings
    results: list[ToolResult] = []
    for call in run.pending:
        if ctx.stopped():
            # answer every pending call, so the model's history stays valid for the next question
            results.append(ToolResult(call.id, call.name, "Not run: the user pressed Stop.", True))
            continue
        if run.model_stop == "max_tokens":
            results.append(ToolResult(call.id, call.name, "Your response was cut off before this call "
                                      "finished. Retry with a shorter step.", True))
            continue
        if call.invalid is not None:
            results.append(ToolResult(call.id, call.name, f"INVALID_JSON: arguments were not a valid JSON "
                                      f"object: {call.invalid[:500]}", True))
            continue
        extra = ""
        if call.name != "submit_report" and run.tool_calls >= run.budget:
            if not run.extended and run.budget < s.max_tool_calls:
                # Still working when the budget ran out: one extension, then wrap up.
                run.extended = True
                run.budget = min(s.max_tool_calls, run.budget + max(3, run.budget // 2))
                ctx.emit("budget_extended", steps=run.budget)
                extra = (f"\n\n[Step budget extended to {run.budget} tool calls. Prioritise what the answer "
                         "still needs, then call submit_report.]")
            else:
                results.append(ToolResult(
                    call.id, call.name, f"Step budget of {run.budget} tool calls reached. Call submit_report "
                    "now with what you have, and note in caveats what you could not check.", True))
                continue
        if call.name != "submit_report":
            run.tool_calls += 1
        ctx.emit("tool_call", id=call.id, name=call.name, input=dict(call.input), step=run.tool_calls)
        out = ctx.toolbox.run(call.name, dict(call.input))
        content, is_error = out.content + extra, out.is_error
        if call.name == "submit_report" and not out.is_error:
            # Self-check before accepting: numbers that match no result go back to the model once.
            g = _ground(ctx, out.artifact)
            if g.ungrounded and run.report_checks == 0:
                run.report_checks += 1
                listed = ", ".join(n.text for n in g.ungrounded[:30])
                content, is_error = (
                    f"Not accepted yet: {len(g.ungrounded)} number(s) in the report match no result you "
                    f"received: {listed}. For each one, copy the value from the result that holds it "
                    "(round for display only, and do not pad with zeros: 240144.58 -> $240,145 or $240.1K), "
                    "query it if you have not, or remove it. Then call submit_report again with the full "
                    "corrected report."), True
                ctx.emit("warning", message=f"Sent the report back to fix {len(g.ungrounded)} number(s) "
                                            "that match no query result.")
            else:
                run.report = out.artifact
        results.append(ToolResult(call.id, call.name, content, is_error))
        ctx.emit("tool_result", id=call.id, name=call.name, content=content, is_error=is_error,
                 **artifact_payload(out.artifact, ctx.store))
    run.pending = []
    ctx.llm.add_tool_results(results)
    if ctx.stopped() and run.report is None:
        return _stop(ctx)

    if run.report is not None:
        return {"next": "finalize"}
    if run.tool_calls >= run.budget:
        run.limit_turns += 1
        if run.limit_turns > 2:
            run.stop = "step_limit"
            ctx.emit("warning", message=f"Stopped after the {run.budget}-call step budget.")
            return {"next": "finalize"}
    return {"next": "call_model"}


def finalize(state: AnalystState, runtime: Runtime[AgentContext]) -> dict:
    ctx = _ctx(runtime)
    run, llm = ctx.run, ctx.llm

    if run.report is not None or run.final_text:
        run.grounding = _ground(ctx)
        if run.report is not None:
            charts = [chart_payload(ctx.toolbox.charts[c], ctx.store)
                      for c in run.report.get("chart_ids", []) if c in ctx.toolbox.charts]
            ctx.emit("report", report=run.report, charts=charts, grounding=grounding_payload(run.grounding))
        if run.grounding.ungrounded:
            nums = ", ".join(n.text for n in run.grounding.ungrounded)
            ctx.emit("warning", message=f"Could not trace these numbers to a query result: {nums}")

    run.cost = llm.pricing.cost(run.usage)
    costs = dict(state.get("costs") or {})
    cur = llm.pricing.currency
    costs[cur] = round(costs.get(cur, 0.0) + run.cost, 6)
    ctx.emit("done", turn_id=run.turn_id, stop=run.stop, tool_calls=run.tool_calls, llm_calls=run.llm_calls,
             budget=run.budget, effort=llm.effort,
             elapsed_s=round(time.perf_counter() - run.started, 1), cost=round(run.cost, 4), currency=cur,
             provider=llm.id, model=llm.model, usage=run.usage,
             final_text=run.final_text if run.report is None else "",
             session_costs={k: round(v, 4) for k, v in costs.items()})

    record = {"id": run.turn_id, "question": run.question, "events": run.events,
              "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "provider": llm.id, "model": llm.model}
    return {
        "next": "end",
        "provider": llm.id,
        "model": llm.model,
        "history": llm.export_history(),
        "queries": ctx.store.query_log(),
        "charts": {k: spec_to_dict(v) for k, v in ctx.toolbox.charts.items()},
        "python_outputs": list(ctx.toolbox.python_outputs),
        "html_reports": dict(ctx.toolbox.html_reports),
        "turns": [*state.get("turns", []), record],
        "costs": costs,
    }


def _ground(ctx: AgentContext, report: dict | None = None) -> GroundingReport:
    # Evidence = the rows the model was actually shown, from this question and earlier ones
    # in the same conversation, plus Python output, the profile and the question.
    run = ctx.run
    report = report if report is not None else run.report
    shown = [r.df.head(ctx.settings.rows_to_model) for r in ctx.store.results.values()]
    texts = [run.question, ctx.profile_text, *ctx.toolbox.python_outputs]
    return check_grounding(answer_text(report, run.final_text), shown, texts)


def answer_text(report: dict | None, final_text: str = "") -> str:
    """Headline + findings + details + caveats as plain text (used for grounding and scoring)."""
    if not report:
        return final_text
    parts = [report.get("headline", "")]
    parts += [d.get("finding", "") for d in report.get("drivers", [])]
    parts.append(report.get("details") or "")
    parts += report.get("caveats", [])
    return "\n".join(p for p in parts if p)


# ----------------------------------------------------------------------
def _route(state: AnalystState) -> str:
    return state["next"]


def build_graph(checkpointer=None):
    g = StateGraph(AnalystState, context_schema=AgentContext)
    g.add_node("start_turn", start_turn)
    g.add_node("call_model", call_model)
    g.add_node("run_tools", run_tools)
    g.add_node("finalize", finalize)
    g.add_edge(START, "start_turn")
    g.add_edge("start_turn", "call_model")
    g.add_conditional_edges("call_model", _route,
                            {"run_tools": "run_tools", "call_model": "call_model", "finalize": "finalize"})
    g.add_conditional_edges("run_tools", _route, {"call_model": "call_model", "finalize": "finalize"})
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)

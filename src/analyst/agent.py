"""AnalystAgent: one conversation over one dataset, run by the LangGraph graph in graph.py.

    agent = AnalystAgent(store, provider="gemini")            # in-memory conversation
    for ev in agent.stream("Why did revenue drop in Q3?"):    # JSON events for the UI
        ...
    res = agent.run("Was it supply or demand?")               # follow-up, same context

With a persistent checkpointer and a thread id (see conversations.py) the same object
reopens a saved conversation: the model's history, the saved query results and the turns
come back from the checkpoint on the next question.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterator

from langgraph.checkpoint.memory import InMemorySaver

from .config import SETTINGS, Settings
from .datastore import DataStore, profile_for_model
from .graph import AgentContext, answer_text, build_graph
from .grounding import GroundingReport
from .llm import LLMProvider, make_provider
from .prompts import carryover_text, system_prompt
from .tools import TOOLS, ToolBox


@dataclass
class Event:
    kind: str  # thinking | text | tool_call | tool_result | report | warning | error | done
    data: dict[str, Any]


@dataclass
class RunResult:
    question: str
    report: dict | None = None
    final_text: str = ""
    grounding: GroundingReport | None = None
    tool_calls: int = 0
    llm_calls: int = 0
    elapsed_s: float = 0.0
    usage: dict[str, int] = field(default_factory=dict)
    cost: float = 0.0
    currency: str = "USD"
    provider: str = ""
    model: str = ""
    stop: str = "completed"  # completed | text_only | step_limit | refusal | api_error
    events: list[Event] = field(default_factory=list)

    def answer_text(self) -> str:
        return answer_text(self.report, self.final_text)


class AnalystAgent:
    def __init__(self, store: DataStore, settings: Settings = SETTINGS, client: Any = None,
                 provider: LLMProvider | str | None = None, checkpointer: Any = None,
                 thread_id: str | None = None, graph: Any = None):
        """`provider` is a provider id ('anthropic', 'gemini', 'sarvam') or instance; default from
        ANALYST_PROVIDER. `client` injects an SDK client (used by tests). Without a checkpointer the
        conversation lives in memory only."""
        self.store = store
        self.settings = settings
        self.profile = store.profile()
        self.profile_text = profile_for_model(self.profile)
        self.toolbox = ToolBox(store)
        self.graph = graph or build_graph(checkpointer or InMemorySaver())
        self.thread_id = thread_id or uuid.uuid4().hex
        self.ctx = AgentContext(store, self.toolbox, self._provider(provider, client), settings, self.profile_text)

    def _provider(self, provider: LLMProvider | str | None, client: Any = None) -> LLMProvider:
        llm = provider if isinstance(provider, LLMProvider) else make_provider(provider, client=client)
        llm.start(system_prompt(self.profile_text, self.settings.max_tool_calls), TOOLS)
        return llm

    @property
    def llm(self) -> LLMProvider:
        return self.ctx.llm

    @property
    def config(self) -> dict:
        # each question is at most ~2 graph steps per tool call, plus start/finalize
        return {"configurable": {"thread_id": self.thread_id},
                "recursion_limit": 2 * (self.settings.max_tool_calls + 6) + 10}

    # ------------------------------------------------------------------
    def stream(self, question: str, turn_id: str | None = None) -> Iterator[dict]:
        """Run one question to completion, yielding JSON-safe events as they happen."""
        tid = turn_id or uuid.uuid4().hex[:12]
        self.ctx.cancel.clear()
        # durability="exit": the conversation is checkpointed once, when the question finishes
        yield from self.graph.stream({"question": question, "turn_id": tid}, self.config, context=self.ctx,
                                     stream_mode="custom", durability="exit")

    def stop(self) -> None:
        """Ask the running question to stop. It ends at the next safe point (between steps, or as
        soon as the model sends more streamed text), answers any pending tool calls with "stopped"
        so the history stays valid, and saves the turn so far."""
        self.ctx.cancel.set()

    def ask(self, question: str) -> Iterator[Event]:
        """Complete events only (streamed reasoning/text pieces are skipped; the full text follows)."""
        for ev in self.stream(question):
            if ev["kind"] == "delta":
                continue
            yield Event(ev["kind"], {k: v for k, v in ev.items() if k != "kind"})

    def run(self, question: str) -> RunResult:
        events = list(self.ask(question))
        run = self.ctx.run
        return RunResult(question=question, report=run.report, final_text=run.final_text,
                         grounding=run.grounding, tool_calls=run.tool_calls, llm_calls=run.llm_calls,
                         elapsed_s=next((e.data["elapsed_s"] for e in events if e.kind == "done"), 0.0),
                         usage=dict(run.usage), cost=run.cost, currency=self.llm.pricing.currency,
                         provider=self.llm.id, model=self.llm.model, stop=run.stop, events=events)

    # ------------------------------------------------------------------
    def state(self) -> dict:
        return dict(self.graph.get_state(self.config).values or {})

    def switch_provider(self, provider: str, client: Any = None) -> None:
        """Continue the conversation on another model. Histories are provider-specific (thinking
        blocks, thought signatures), so the new model gets a text recap of the conversation so far
        with its first question; query results and charts stay available by id."""
        state = self.state()
        self.ctx.llm = self._provider(provider, client)
        turns = state.get("turns", [])
        if not turns:
            return
        notice = {"id": uuid.uuid4().hex[:12], "kind": "notice",
                  "text": f"Switched to {self.llm.label} ({self.llm.model}). It continues from a recap of the "
                          "conversation above; earlier results and charts are still available.",
                  "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        self.graph.update_state(self.config, {
            "provider": self.llm.id, "model": self.llm.model, "history": [],
            "carryover": carryover_text(turns, state.get("queries", [])),
            "turns": [*turns, notice],
        }, as_node="finalize")

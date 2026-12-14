"""Provider-neutral interface the agent loop talks to.

Each provider keeps the conversation in its *own* native format (Claude
content blocks with thinking, Gemini Contents with thought signatures, Sarvam
OpenAI-style messages). That matters: Claude and Gemini both require the
model's turns to be sent back exactly as returned. The agent only ever sees
the neutral `ModelTurn` below.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable

# Live output while a model call is running: on_delta("thinking" | "text", piece_of_text)
OnDelta = Callable[[str, str], None]

USAGE_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


class LLMError(RuntimeError):
    """A provider call failed in a way the user should see (auth, quota, bad request...)."""


@dataclass(frozen=True)
class Pricing:
    """Price per million tokens, in `currency`."""

    input: float
    output: float
    cache_read: float = 0.0
    cache_write: float = 0.0
    currency: str = "USD"

    def cost(self, usage: dict[str, int]) -> float:
        return (
            usage.get("input_tokens", 0) * self.input
            + usage.get("output_tokens", 0) * self.output
            + usage.get("cache_read_input_tokens", 0) * self.cache_read
            + usage.get("cache_creation_input_tokens", 0) * self.cache_write
        ) / 1_000_000


@dataclass
class ToolSpec:
    name: str
    description: str
    schema: dict  # JSON Schema for the input object


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict
    invalid: str | None = None  # set when the model's arguments were not valid JSON


@dataclass
class ToolResult:
    call_id: str
    name: str
    content: str
    is_error: bool = False


@dataclass
class ModelTurn:
    texts: list[str] = field(default_factory=list)
    thinking: list[str] = field(default_factory=list)
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop: str = "end_turn"  # end_turn | tool_use | max_tokens | refusal
    refusal_reason: str | None = None
    notices: list[str] = field(default_factory=list)  # e.g. "fell back to another model"
    usage: dict[str, int] = field(default_factory=dict)  # normalised to USAGE_KEYS


class LLMProvider(ABC):
    id: str = ""
    label: str = ""

    def __init__(self, model: str, pricing: Pricing, effort: str, max_tokens: int):
        self.model = model
        self.pricing = pricing
        self.effort = effort
        self.max_tokens = max_tokens
        self.system = ""
        self.tools: list[ToolSpec] = []

    def start(self, system: str, tools: list[ToolSpec]) -> None:
        """Set the system prompt and tools for this conversation (called once)."""
        self.system = system
        self.tools = tools

    @abstractmethod
    def add_user_text(self, text: str) -> None: ...

    @abstractmethod
    def complete(self, on_delta: OnDelta | None = None) -> ModelTurn:
        """Call the model on the current history, append its reply to history, return it.
        With `on_delta`, stream: reasoning and text pieces are passed to it as they arrive."""

    @abstractmethod
    def add_tool_results(self, results: list[ToolResult]) -> None: ...

    @abstractmethod
    def export_history(self) -> list:
        """The native conversation as JSON-safe data (saved by the LangGraph checkpointer)."""

    @abstractmethod
    def load_history(self, history: list) -> None:
        """Restore a conversation saved with export_history (same provider and model)."""

    def describe(self) -> dict[str, Any]:
        return {"provider": self.id, "provider_label": self.label, "model": self.model,
                "effort": self.effort, "currency": self.pricing.currency}

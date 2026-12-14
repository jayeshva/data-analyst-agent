"""Sarvam AI provider (official `sarvamai` SDK, chat completions with tool calling).

Sarvam's API is OpenAI-shaped: tools as {"type": "function", ...}, replies with
message.tool_calls (arguments as a JSON string), results sent back as
role="tool" messages. Prices are in Indian rupees.
"""

from __future__ import annotations

import json
import os
from types import SimpleNamespace as NS
from typing import Any

from .base import LLMError, LLMProvider, ModelTurn, OnDelta, ToolCall, ToolResult


class SarvamProvider(LLMProvider):
    id = "sarvam"
    label = "Sarvam AI"

    def __init__(self, *args, client: Any = None, **kw):
        super().__init__(*args, **kw)
        self._client = client
        self.messages: list[dict] = []

    @property
    def client(self):
        if self._client is None:
            from sarvamai import SarvamAI

            key = os.getenv("SARVAM_API_KEY")
            if not key:
                raise LLMError("No Sarvam API key found. Set SARVAM_API_KEY in .env, then restart the server.")
            self._client = SarvamAI(api_subscription_key=key)
        return self._client

    def start(self, system, tools) -> None:
        super().start(system, tools)
        self.messages = [{"role": "system", "content": system}]

    def _tools(self) -> list[dict]:
        return [{"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.schema}}
                for t in self.tools]

    def add_user_text(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

    def complete(self, on_delta: OnDelta | None = None) -> ModelTurn:
        from sarvamai.core.api_error import ApiError

        opts: dict = {"max_retries": 2, "timeout_in_seconds": 300}
        if on_delta is not None:
            opts["additional_body_parameters"] = {"stream_options": {"include_usage": True}}
        try:
            resp = self.client.chat.completions(
                model=self.model,
                messages=self.messages,
                tools=self._tools(),
                tool_choice="auto",
                reasoning_effort=self.effort,
                max_tokens=self.max_tokens,  # reasoning tokens count toward this limit
                request_options=opts,
                **({"stream": True} if on_delta is not None else {}),
            )
            if not hasattr(resp, "choices"):  # a stream of chunks
                resp = _collect(resp, on_delta)
        except ApiError as e:
            raise LLMError(_error_text(e)) from e

        choice = resp.choices[0]
        msg = choice.message
        u = resp.usage
        cached = getattr(getattr(u, "prompt_tokens_details", None), "cached_tokens", None) or 0 if u else 0
        turn = ModelTurn(usage={
            "input_tokens": max(0, ((u.prompt_tokens or 0) if u else 0) - cached),
            "output_tokens": (u.completion_tokens or 0) if u else 0,
            "cache_read_input_tokens": cached,
            "cache_creation_input_tokens": 0,
        })
        if getattr(msg, "reasoning_content", None):
            turn.thinking.append(msg.reasoning_content)
        if msg.content and msg.content.strip():
            turn.texts.append(msg.content)

        native_calls = []
        for tc in msg.tool_calls or []:
            args_text = tc.function.arguments or "{}"
            native_calls.append({"id": tc.id, "type": "function",
                                 "function": {"name": tc.function.name, "arguments": args_text}})
            try:
                args = json.loads(args_text)
                if not isinstance(args, dict):
                    raise ValueError("arguments must be a JSON object")
                turn.tool_calls.append(ToolCall(tc.id, tc.function.name, args))
            except ValueError:
                turn.tool_calls.append(ToolCall(tc.id, tc.function.name, {}, invalid=args_text))

        assistant: dict = {"role": "assistant", "content": msg.content or ""}
        if native_calls:
            assistant["tool_calls"] = native_calls
        self.messages.append(assistant)

        if getattr(msg, "refusal", None) or choice.finish_reason == "content_filter":
            turn.stop = "refusal"
            turn.refusal_reason = getattr(msg, "refusal", None) or "Sarvam's content filter stopped the reply."
        elif choice.finish_reason == "length":
            turn.stop = "max_tokens"
        elif turn.tool_calls:
            turn.stop = "tool_use"
        return turn

    def export_history(self) -> list:
        return [dict(m) for m in self.messages[1:]]  # the system message is rebuilt by start()

    def load_history(self, history: list) -> None:
        self.messages = self.messages[:1] + [dict(m) for m in history]

    def add_tool_results(self, results: list[ToolResult]) -> None:
        for r in results:
            content = f"ERROR: {r.content}" if r.is_error else r.content
            self.messages.append({"role": "tool", "tool_call_id": r.call_id, "content": content})


def _collect(chunks, on_delta: OnDelta):
    """Stream chunks -> one response shaped like the non-streaming one (OpenAI-style deltas;
    tool-call names and JSON arguments arrive in pieces keyed by index)."""
    content, reasoning, refusal = [], [], []
    calls: dict[int, dict] = {}
    finish, usage = None, None
    for ch in chunks:
        usage = getattr(ch, "usage", None) or usage
        for c in ch.choices or []:
            d = c.delta
            if getattr(d, "reasoning_content", None):
                reasoning.append(d.reasoning_content)
                on_delta("thinking", d.reasoning_content)
            if d.content:
                content.append(d.content)
                on_delta("text", d.content)
            if getattr(d, "refusal", None):
                refusal.append(d.refusal)
            for tc in d.tool_calls or []:
                e = calls.setdefault(tc.index, {"id": None, "name": "", "args": ""})
                e["id"] = tc.id or e["id"]
                if tc.function is not None:
                    e["name"] += getattr(tc.function, "name", None) or ""
                    e["args"] += getattr(tc.function, "arguments", None) or ""
            finish = c.finish_reason or finish
    tool_calls = [NS(id=e["id"] or f"call_{i}", function=NS(name=e["name"], arguments=e["args"] or "{}"))
                  for i, e in sorted(calls.items())]
    msg = NS(content="".join(content), reasoning_content="".join(reasoning) or None,
             refusal="".join(refusal) or None, tool_calls=tool_calls or None)
    return NS(choices=[NS(message=msg, finish_reason=finish)], usage=usage)


def _error_text(e: Exception) -> str:
    code = getattr(e, "status_code", None)
    body = getattr(e, "body", None)
    detail = body.get("error", {}).get("message") if isinstance(body, dict) else body
    said = f" Sarvam said: {detail}" if detail else ""
    if code in (401, 403):
        return f"Sarvam rejected the API key. Check SARVAM_API_KEY in .env and restart the server.{said}"
    if code == 402:
        return f"Sarvam account is out of credits.{said}"
    if code == 429:
        return f"Sarvam rate limit reached. Try again shortly.{said}"
    return f"Sarvam API error {code or ''}: {detail or e}".strip()

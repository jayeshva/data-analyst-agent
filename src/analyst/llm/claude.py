"""Claude (Anthropic Messages API) provider."""

from __future__ import annotations

from typing import Any

import anthropic

from .base import LLMError, LLMProvider, ModelTurn, OnDelta, ToolCall, ToolResult

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeProvider(LLMProvider):
    id = "anthropic"
    label = "Claude"

    def __init__(self, *args, client: Any = None, **kw):
        super().__init__(*args, **kw)
        self._client = client
        self.messages: list[dict] = []

    @property
    def client(self):
        if self._client is None:
            self._client = anthropic.Anthropic()
        return self._client

    def _tools(self) -> list[dict]:
        # strict: the API guarantees inputs match the schema
        return [{"name": t.name, "description": t.description, "strict": True, "input_schema": t.schema}
                for t in self.tools]

    def add_user_text(self, text: str) -> None:
        block = {"type": "text", "text": text}
        if self.messages and self.messages[-1]["role"] == "user":
            # previous turn ended with tool results (submit_report): same user turn
            self.messages[-1]["content"] = list(self.messages[-1]["content"]) + [block]
        else:
            self.messages.append({"role": "user", "content": [block]})

    def complete(self, on_delta: OnDelta | None = None) -> ModelTurn:
        kwargs = dict(
            model=self.model,
            max_tokens=self.max_tokens,
            system=[{"type": "text", "text": self.system, "cache_control": {"type": "ephemeral"}}],
            tools=self._tools(),
            messages=self.messages,
            thinking={"type": "adaptive", "display": "summarized"},
            output_config={"effort": self.effort},
            cache_control={"type": "ephemeral"},  # caches the growing conversation prefix
            betas=[FALLBACK_BETA],
            fallbacks="default",  # on a policy decline, the API retries on its default fallback model
        )
        api = self.client.beta.messages
        try:
            if on_delta is not None and hasattr(api, "stream"):
                # Stream so the UI can show the reasoning summary and text as they are written.
                with api.stream(**kwargs) as stream:
                    for ev in stream:
                        if ev.type != "content_block_delta":
                            continue
                        d = ev.delta
                        if d.type == "thinking_delta" and d.thinking:
                            on_delta("thinking", d.thinking)
                        elif d.type == "text_delta" and d.text:
                            on_delta("text", d.text)
                    resp = stream.get_final_message()
            else:
                resp = api.create(**kwargs)
        except anthropic.APIError as e:
            raise LLMError(_error_text(e)) from e
        except TypeError as e:
            # the SDK raises TypeError (not an APIError) when no credentials are configured
            if "authentication method" not in str(e):
                raise
            raise LLMError("No Claude API credentials found. Run `ant auth login` or set "
                           "ANTHROPIC_API_KEY, then restart the server.") from e

        # Append exactly as returned (thinking blocks included), as the API requires.
        self.messages.append({"role": "assistant", "content": resp.content})
        turn = ModelTurn(usage={k: getattr(resp.usage, k, 0) or 0 for k in
                                ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")})
        for b in resp.content:
            if b.type == "thinking" and getattr(b, "thinking", ""):
                turn.thinking.append(b.thinking)
            elif b.type == "text" and b.text.strip():
                turn.texts.append(b.text)
            elif b.type == "tool_use":
                turn.tool_calls.append(ToolCall(b.id, b.name, dict(b.input)))
            elif b.type == "fallback":
                turn.notices.append(f"{b.from_.model} declined; continued on {b.to.model}.")
        if resp.stop_reason == "refusal":
            turn.stop = "refusal"
            turn.refusal_reason = getattr(getattr(resp, "stop_details", None), "explanation", None)
        elif resp.stop_reason == "max_tokens":
            turn.stop = "max_tokens"
        elif turn.tool_calls:
            turn.stop = "tool_use"
        return turn

    def export_history(self) -> list:
        return [{"role": m["role"], "content": [_block(b) for b in m["content"]]} for m in self.messages]

    def load_history(self, history: list) -> None:
        self.messages = [{"role": m["role"], "content": list(m["content"])} for m in history]

    def add_tool_results(self, results: list[ToolResult]) -> None:
        blocks = []
        for r in results:
            b = {"type": "tool_result", "tool_use_id": r.call_id, "content": r.content}
            if r.is_error:
                b["is_error"] = True
            blocks.append(b)
        self.messages.append({"role": "user", "content": blocks})


def _block(b: Any) -> dict:
    """SDK content block -> plain dict the API accepts back (thinking signatures included)."""
    if isinstance(b, dict):
        return b
    if hasattr(b, "model_dump"):
        return b.model_dump(mode="json", by_alias=True, exclude_none=True)
    return {k: v for k, v in vars(b).items() if v is not None}  # test doubles


def _error_text(e: anthropic.APIError) -> str:
    if isinstance(e, anthropic.AuthenticationError):
        return "Claude API authentication failed. Run `ant auth login` or set ANTHROPIC_API_KEY."
    if isinstance(e, anthropic.RateLimitError):
        return "Rate limited by the Claude API (after retries). Try again shortly."
    if isinstance(e, anthropic.BadRequestError):
        return f"Bad request to the Claude API: {e.message}"
    if isinstance(e, anthropic.APIStatusError):
        return f"Claude API error {e.status_code}: {e.message}"
    if isinstance(e, anthropic.APIConnectionError):
        return "Could not reach the Claude API. Check the network connection."
    return f"Claude API error: {e}"

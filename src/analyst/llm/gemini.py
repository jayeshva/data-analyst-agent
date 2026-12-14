"""Google Gemini provider (google-genai SDK, generateContent with manual function calling).

Two endpoints, chosen from the environment:
- Gemini Developer API (default): GEMINI_API_KEY from Google AI Studio.
- Vertex AI on Google Cloud: GOOGLE_GENAI_USE_VERTEXAI=true plus either
  GOOGLE_CLOUD_PROJECT (+ GOOGLE_CLOUD_LOCATION, default "global") with Application
  Default Credentials (`gcloud auth application-default login` or a service account),
  or a Vertex AI API key in VERTEX_API_KEY (express mode).
"""

from __future__ import annotations

import os
from typing import Any

from .base import LLMError, LLMProvider, ModelTurn, OnDelta, ToolCall, ToolResult

_REFUSAL_REASONS = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"}


def use_vertex() -> bool:
    return os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "").strip().lower() in ("1", "true", "yes")


def adc_available() -> bool:
    """Whether Application Default Credentials exist on this machine, checked from files only
    (no network): a service-account file, or a `gcloud auth application-default login`.
    ANALYST_VERTEX_AUTH=adc forces ADC (e.g. on Google Cloud, where the metadata server signs in)."""
    if os.getenv("ANALYST_VERTEX_AUTH", "").strip().lower() == "adc":
        return True
    sa = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
    if sa and os.path.isfile(sa):
        return True
    gcloud = os.getenv("CLOUDSDK_CONFIG") or os.path.join(os.path.expanduser("~"), ".config", "gcloud")
    return os.path.isfile(os.path.join(gcloud, "application_default_credentials.json"))


def client_kwargs() -> dict[str, Any] | None:
    """Arguments for genai.Client from the environment, or None if nothing is configured.

    Vertex AI: project + Application Default Credentials when those credentials exist here;
    otherwise the Vertex API key (express mode). So the same .env works on a laptop with a
    gcloud login and on a host such as Render that only has the key."""
    if use_vertex():
        project = os.getenv("GOOGLE_CLOUD_PROJECT")
        key = os.getenv("VERTEX_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if project and (adc_available() or not key):
            return {"vertexai": True, "project": project,
                    "location": os.getenv("GOOGLE_CLOUD_LOCATION") or "global"}
        return {"vertexai": True, "api_key": key} if key else None
    key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    return {"api_key": key} if key else None


class GeminiProvider(LLMProvider):
    id = "gemini"
    label = "Gemini"

    def __init__(self, *args, client: Any = None, **kw):
        super().__init__(*args, **kw)
        self._client = client
        self.contents: list = []  # list[types.Content], model turns kept exactly as returned
        self._native_ids: dict[str, str | None] = {}  # our call id -> id Gemini sent (may be None)

    @property
    def client(self):
        if self._client is None:
            from google import genai

            kw = client_kwargs()
            if kw is None:
                raise LLMError(
                    "Vertex AI is on but not configured. Set GOOGLE_CLOUD_PROJECT (and run "
                    "`gcloud auth application-default login`) or VERTEX_API_KEY in .env, then restart the server."
                    if use_vertex() else
                    "No Gemini API key found. Set GEMINI_API_KEY in .env (or GOOGLE_GENAI_USE_VERTEXAI=true "
                    "for Google Cloud), then restart the server.")
            self._client = genai.Client(**kw)
        return self._client

    @property
    def endpoint(self) -> str:
        kw = client_kwargs() or {}
        if not kw.get("vertexai"):
            return "Gemini API"
        return f"Vertex AI ({kw['project']}, {kw['location']})" if kw.get("project") else "Vertex AI (API key)"

    def describe(self) -> dict[str, Any]:
        return {**super().describe(), "endpoint": self.endpoint}

    def _config(self):
        from google.genai import types

        decls = [types.FunctionDeclaration(name=t.name, description=t.description, parameters_json_schema=t.schema)
                 for t in self.tools]
        return types.GenerateContentConfig(
            system_instruction=self.system,
            tools=[types.Tool(function_declarations=decls)],
            # we run the tools ourselves (guardrails, step limit, events)
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            thinking_config=types.ThinkingConfig(include_thoughts=True, thinking_level=self.effort),
            max_output_tokens=self.max_tokens,
        )

    def add_user_text(self, text: str) -> None:
        from google.genai import types

        part = types.Part.from_text(text=text)
        last = self.contents[-1] if self.contents else None
        if last is None or last.role != "user":
            self.contents.append(types.Content(role="user", parts=[part]))
            return
        responses = [p for p in last.parts or [] if p.function_response is not None]
        if not responses:
            last.parts = [*(last.parts or []), part]
            return
        # The previous question ended with function responses (e.g. submit_report). Vertex AI rejects
        # a new question mixed into that turn ("Requests ending with a model turn are not supported"),
        # so close the tool exchange with a short model turn and ask in a fresh user turn. Text already
        # in that turn is a question whose request failed; it is dropped (the user re-asks it).
        last.parts = responses
        self.contents.append(types.Content(role="model", parts=[types.Part.from_text(text="Done.")]))
        self.contents.append(types.Content(role="user", parts=[part]))

    def complete(self, on_delta: OnDelta | None = None) -> ModelTurn:
        from google.auth import exceptions as auth_errors
        from google.genai import errors

        models = self.client.models
        try:
            if on_delta is not None and hasattr(models, "generate_content_stream"):
                resp = self._stream(models, on_delta)
            else:
                resp = models.generate_content(model=self.model, contents=self.contents, config=self._config())
        except errors.APIError as e:
            raise LLMError(_error_text(e, self.model, vertex=use_vertex())) from e
        except auth_errors.GoogleAuthError as e:
            raise LLMError(
                "Google Cloud sign-in failed. Set VERTEX_API_KEY (works anywhere, including hosted "
                "deployments), or run `gcloud auth application-default login`, or set "
                f"GOOGLE_APPLICATION_CREDENTIALS to a service-account file; then restart the server. ({e})"
            ) from e

        u = resp.usage_metadata
        cached = (u.cached_content_token_count or 0) if u else 0
        turn = ModelTurn(usage={
            "input_tokens": max(0, ((u.prompt_token_count or 0) if u else 0) - cached),
            "output_tokens": ((u.candidates_token_count or 0) + (u.thoughts_token_count or 0)) if u else 0,
            "cache_read_input_tokens": cached,
            "cache_creation_input_tokens": 0,
        })

        if not resp.candidates:
            block = getattr(getattr(resp, "prompt_feedback", None), "block_reason", None)
            turn.stop = "refusal"
            turn.refusal_reason = f"Gemini blocked the request ({_name(block) or 'no candidates returned'})."
            return turn

        cand = resp.candidates[0]
        if cand.content is not None:
            # Keep the model's content untouched: function calls carry thought signatures
            # that must be sent back on the next request.
            self.contents.append(cand.content)
            for i, p in enumerate(cand.content.parts or []):
                if p.function_call is not None:
                    fc = p.function_call
                    call_id = fc.id or f"call_{len(self.contents)}_{i}"
                    self._native_ids[call_id] = fc.id
                    turn.tool_calls.append(ToolCall(call_id, fc.name, dict(fc.args or {})))
                elif p.text and p.thought:
                    turn.thinking.append(p.text)
                elif p.text and p.text.strip():
                    turn.texts.append(p.text)

        reason = _name(cand.finish_reason)
        if reason in _REFUSAL_REASONS:
            turn.stop = "refusal"
            turn.refusal_reason = f"Gemini stopped for {reason.lower().replace('_', ' ')} reasons."
        elif reason == "MAX_TOKENS":
            turn.stop = "max_tokens"
        elif reason == "MALFORMED_FUNCTION_CALL" and not turn.tool_calls:
            turn.notices.append("Gemini produced a malformed tool call; asking it to retry.")
            self.add_user_text("Your last tool call was malformed. Call the tool again with valid arguments.")
            turn.stop = "retry"
        elif turn.tool_calls:
            turn.stop = "tool_use"
        return turn

    def _stream(self, models, on_delta: OnDelta):
        """Stream, pass thoughts/text to on_delta, and rebuild one response from the chunks.
        Parts are kept as received (a thought signature can arrive on its own, even on an empty text
        part); only adjacent plain text pieces without signatures are joined."""
        from google.genai import types

        parts: list = []
        finish, usage, feedback, any_candidate = None, None, None, False
        for chunk in models.generate_content_stream(model=self.model, contents=self.contents, config=self._config()):
            usage = chunk.usage_metadata or usage
            feedback = getattr(chunk, "prompt_feedback", None) or feedback
            if not chunk.candidates:
                continue
            any_candidate = True
            cand = chunk.candidates[0]
            finish = cand.finish_reason or finish
            for p in (cand.content.parts if cand.content and cand.content.parts else []):
                if p.text and p.function_call is None:
                    on_delta("thinking" if p.thought else "text", p.text)
                prev = parts[-1] if parts else None
                if prev is not None and _plain_text(prev) and _plain_text(p) and bool(prev.thought) == bool(p.thought):
                    parts[-1] = types.Part(text=prev.text + p.text, thought=prev.thought)
                else:
                    parts.append(p)
        candidates = [types.Candidate(content=types.Content(role="model", parts=parts), finish_reason=finish)] \
            if any_candidate else []
        return types.GenerateContentResponse(candidates=candidates, usage_metadata=usage, prompt_feedback=feedback)

    def export_history(self) -> list:
        # bytes (thought signatures) are base64 in JSON mode; load with model_validate_json
        return [{"content": c.model_dump_json(exclude_none=True)} for c in self.contents] + \
            [{"ids": self._native_ids}]

    def load_history(self, history: list) -> None:
        from google.genai import types

        self.contents = [types.Content.model_validate_json(h["content"]) for h in history if "content" in h]
        for h in history:
            if "ids" in h:
                self._native_ids = dict(h["ids"])

    def add_tool_results(self, results: list[ToolResult]) -> None:
        from google.genai import types

        parts = [
            types.Part.from_function_response(
                name=r.name, id=self._native_ids.get(r.call_id, r.call_id),
                response={"error": r.content} if r.is_error else {"result": r.content},
            )
            for r in results
        ]
        self.contents.append(types.Content(role="user", parts=parts))


def _plain_text(p) -> bool:
    return (p.text is not None and p.function_call is None and p.function_response is None
            and not p.thought_signature and p.inline_data is None)


def _name(v: Any) -> str:
    return getattr(v, "name", None) or (str(v) if v else "")


def _error_text(e: Exception, model: str = "", vertex: bool = False) -> str:
    code = getattr(e, "code", None)
    status = getattr(e, "status", None) or ""
    msg = (getattr(e, "message", None) or str(e)).strip()
    detail = f" Google said: {status} {msg}".rstrip() if msg else ""
    if code == 401 or (code == 400 and ("API_KEY_INVALID" in str(e) or "API key not valid" in msg)):
        return f"Gemini rejected the API key. Check GEMINI_API_KEY in .env and restart the server.{detail}"
    if code == 400 and "Invalid Endpoint name" in msg:
        return (f"Vertex AI doesn't recognise the model '{model}'. Model ids are lowercase (e.g. gemini-4-carbon, "
                "gemini-4-hydrogen, gemini-3.6-flash); check GEMINI_MODEL in .env and that the model is offered "
                f"in GOOGLE_CLOUD_LOCATION, then restart the server.{detail}")
    if code == 403 and vertex:
        return ("Vertex AI refused access (403). Check that the Vertex AI API is enabled in the project and that "
                "your account or service account has the 'Vertex AI User' role, and that the model is offered "
                f"in GOOGLE_CLOUD_LOCATION.{detail}")
    if code == 404 and vertex:
        return (f"Vertex AI can't find model '{model}' in this project/location. Try GOOGLE_CLOUD_LOCATION=global "
                f"or set GEMINI_MODEL to a model enabled for the project.{detail}")
    if code == 403 and "are blocked" in msg:
        return ("Gemini refused access (403): this API key has API restrictions that exclude the Gemini API. "
                "In Google Cloud Console → APIs & Services → Credentials, add 'Generative Language API' to the "
                "key's allowed APIs (or remove the restriction), or create a new key at aistudio.google.com/apikey."
                f"{detail}")
    if code == 403:
        return ("Gemini refused access (403): the key works, but it isn't allowed to use this model or API. "
                "Enable the Gemini API for the key's project, check any key restrictions, "
                f"or set GEMINI_MODEL to a model your key can use.{detail}")
    if code == 404:
        return f"Gemini model '{model}' not found for this key. Set GEMINI_MODEL in .env.{detail}"
    if code == 429:
        return f"Gemini rate limit or quota reached. Try again shortly.{detail}"
    return f"Gemini API error {code or ''}:{detail or ' ' + str(e)}".strip()

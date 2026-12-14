"""LLM providers: Claude (Anthropic), Gemini (Google) and Sarvam AI.

Pick one with ANALYST_PROVIDER (anthropic | gemini | sarvam), per session in
the UI, or with --provider in the eval runner. Keys come from the environment
(.env): ANTHROPIC_API_KEY or `ant auth login`, GEMINI_API_KEY (or Vertex AI on Google
Cloud: GOOGLE_GENAI_USE_VERTEXAI=true + GOOGLE_CLOUD_PROJECT), SARVAM_API_KEY.
"""

from __future__ import annotations

from .. import config as _config  # noqa: F401  (loads .env before the provider settings are read)

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .base import LLMError, LLMProvider, ModelTurn, Pricing, ToolCall, ToolResult, ToolSpec
from .claude import ClaudeProvider
from .gemini import GeminiProvider, client_kwargs as _gemini_client_kwargs
from .sarvam import SarvamProvider


@dataclass(frozen=True)
class ProviderConfig:
    id: str
    label: str
    cls: type[LLMProvider]
    model: str
    effort: str
    max_tokens: int
    pricing: Pricing
    key_env: tuple[str, ...]
    key_hint: str


def _env(name: str, default: str) -> str:
    return os.getenv(name) or default


PROVIDERS: dict[str, ProviderConfig] = {
    "anthropic": ProviderConfig(
        "anthropic", "Claude", ClaudeProvider,
        model=_env("CLAUDE_MODEL", _env("ANALYST_MODEL", "claude-opus-5-5")),
        effort=_env("CLAUDE_EFFORT", _env("ANALYST_EFFORT", "high")),  # low|medium|high|xhigh|max
        max_tokens=int(_env("CLAUDE_MAX_TOKENS", "20000")),
        pricing=Pricing(input=4.00, output=20.00, cache_read=0.20, cache_write=5.00, currency="USD"),
        key_env=("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"),
        key_hint="Run `ant auth login` or set ANTHROPIC_API_KEY",
    ),
    "gemini": ProviderConfig(
        "gemini", "Gemini", GeminiProvider,
        model=_env("GEMINI_MODEL", "gemini-4-carbon").strip().lower(),  # model ids are lowercase
        effort=_env("GEMINI_THINKING_LEVEL", "high"),  # low|medium|high on gemini-4-carbon
        max_tokens=int(_env("GEMINI_MAX_TOKENS", "24000")),
        pricing=Pricing(input=4.00, output=20.00, cache_read=0.20, currency="USD"),  # gemini-4-carbon list price
        key_env=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        key_hint="Set GEMINI_API_KEY in .env, or GOOGLE_GENAI_USE_VERTEXAI=true + GOOGLE_CLOUD_PROJECT for Vertex AI",
    ),
    "sarvam": ProviderConfig(
        "sarvam", "Sarvam AI", SarvamProvider,
        model=_env("SARVAM_MODEL", "sarvam-105b"),
        effort=_env("SARVAM_REASONING_EFFORT", "medium"),  # none|low|medium|high|max
        # reasoning counts toward max_tokens; the Starter plan caps it at 4096
        max_tokens=int(_env("SARVAM_MAX_TOKENS", "4096")),
        pricing=Pricing(input=10.0, output=25.0, cache_read=0.25, currency="INR"),  # ₹ per 1M tokens
        key_env=("SARVAM_API_KEY",),
        key_hint="Set SARVAM_API_KEY in .env",
    ),
}

DEFAULT_PROVIDER = _env("ANALYST_PROVIDER", "anthropic")


def has_credentials(pid: str) -> bool:
    cfg = PROVIDERS[pid]
    if pid == "gemini":  # AI Studio key, or Vertex AI (project + ADC, or a Vertex API key)
        return _gemini_client_kwargs() is not None
    if any((os.getenv(k) or "").strip() for k in cfg.key_env):  # an empty or blank value is no key
        return True
    # `ant auth login` stores a profile the Anthropic SDK reads automatically
    if pid != "anthropic":
        return False
    try:
        return (Path.home() / ".config" / "anthropic").exists()
    except (OSError, RuntimeError):  # unreadable or unknown home folder: no profile
        return False


def provider_info(pid: str) -> dict[str, Any]:
    cfg = PROVIDERS[pid]
    return {"id": pid, "label": cfg.label, "model": cfg.model, "effort": cfg.effort,
            "currency": cfg.pricing.currency, "available": has_credentials(pid), "key_hint": cfg.key_hint}


def make_provider(pid: str | None = None, client: Any = None) -> LLMProvider:
    pid = pid or DEFAULT_PROVIDER
    if pid not in PROVIDERS:
        raise ValueError(f"Unknown provider '{pid}'. Choose one of: {', '.join(PROVIDERS)}.")
    cfg = PROVIDERS[pid]
    return cfg.cls(cfg.model, cfg.pricing, cfg.effort, cfg.max_tokens, client=client)


__all__ = ["PROVIDERS", "DEFAULT_PROVIDER", "LLMError", "LLMProvider", "ModelTurn", "Pricing", "ToolCall",
           "ToolResult", "ToolSpec", "has_credentials", "make_provider", "provider_info"]

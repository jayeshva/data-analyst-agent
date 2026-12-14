"""Runtime settings. Every value can be overridden with an environment variable."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


def _int(name: str, default: int) -> int:
    return int(os.getenv(name, default))


def _float(name: str, default: float) -> float:
    return float(os.getenv(name, default))


@dataclass(frozen=True)
class Settings:
    # Model, effort, token limits and prices are per provider: see analyst/llm/__init__.py

    # Guardrails
    max_tool_calls: int = _int("ANALYST_MAX_TOOL_CALLS", 30)  # ceiling; each question gets its own budget (budget.py)
    sql_timeout_s: float = _float("ANALYST_SQL_TIMEOUT_S", 20.0)
    python_timeout_s: float = _float("ANALYST_PYTHON_TIMEOUT_S", 30.0)
    python_memory_mb: int = _int("ANALYST_PYTHON_MEMORY_MB", 1024)

    # How much of each result the model sees (keeps context and cost bounded)
    rows_to_model: int = _int("ANALYST_ROWS_TO_MODEL", 50)
    chars_to_model: int = _int("ANALYST_CHARS_TO_MODEL", 6000)
    # How many rows are kept server-side per result (for charts and grounding)
    max_result_rows: int = _int("ANALYST_MAX_RESULT_ROWS", 10000)

    # Upload limits
    max_upload_mb: int = _int("ANALYST_MAX_UPLOAD_MB", 200)
    max_rows: int = _int("ANALYST_MAX_ROWS", 5_000_000)


SETTINGS = Settings()

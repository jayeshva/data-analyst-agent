"""Run model-written Python in a separate, restricted process."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from .config import SETTINGS

RUNNER = Path(__file__).with_name("sandbox_runner.py")


@dataclass
class PythonResult:
    ok: bool
    stdout: str
    error: str | None
    elapsed_s: float


def run_python(code: str, frames: dict[str, pd.DataFrame], timeout_s: float | None = None) -> PythonResult:
    """Execute `code` with `frames` available as DataFrames (by name and in `dfs`).

    The child gets an empty environment (no API keys), an isolated interpreter
    (-I: no user site-packages, no cwd on sys.path), a scratch working
    directory, CPU/memory limits and a wall-clock timeout.
    """
    timeout_s = timeout_s or SETTINGS.python_timeout_s
    with tempfile.TemporaryDirectory(prefix="analyst_sbx_") as tmp:
        for name, df in frames.items():
            safe = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in name)
            df.to_parquet(Path(tmp) / f"{safe}.parquet", index=False)
        env = {
            "PATH": os.path.dirname(sys.executable),
            "SANDBOX_CPU_S": str(int(timeout_s)),
            "SANDBOX_MEM_MB": str(SETTINGS.python_memory_mb),
            "PYTHONDONTWRITEBYTECODE": "1",
            "OPENBLAS_NUM_THREADS": "1",
        }
        start = time.perf_counter()
        try:
            proc = subprocess.run(
                [sys.executable, "-I", str(RUNNER), tmp],
                input=code, capture_output=True, text=True, timeout=timeout_s, cwd=tmp, env=env,
            )
        except subprocess.TimeoutExpired:
            return PythonResult(False, "", f"Timed out after {timeout_s:.0f}s.", time.perf_counter() - start)
        elapsed = time.perf_counter() - start

    lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("{")]
    if not lines:
        err = proc.stderr.strip()[-2000:] or f"Sandbox exited with code {proc.returncode}."
        return PythonResult(False, "", err, elapsed)
    data = json.loads(lines[-1])
    return PythonResult(bool(data["ok"]), data["stdout"], data["error"], elapsed)

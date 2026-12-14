"""Child-process entry point for sandboxed Python. Not imported by the app.

Invoked as:  python -I sandbox_runner.py <workdir>   (user code on stdin)

Order matters:
1. apply resource limits (CPU seconds, memory where the OS supports it),
2. import pandas/numpy and load the input frames from <workdir>,
3. install an audit hook that blocks network, subprocesses, file writes,
   directory listing and any file read outside the Python installation,
4. exec the user code with stdout captured, then print one JSON result line
   to the real stdout.

The audit hook is permanent for the life of the process (CPython does not
let code remove audit hooks, and adding new ones is blocked too). It is a
strong second layer, not a replacement for OS isolation: production runs
this inside a container with no network and a read-only filesystem (see
docs/REQUIREMENTS.md, NFR-SEC).
"""

import io
import json
import os
import sys
import traceback

MAX_OUT = 8000


def _limits(cpu_s: int, mem_mb: int) -> None:
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s))
        try:
            b = mem_mb * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (b, b))
        except (ValueError, OSError):
            pass  # not supported on macOS; the parent's wall-clock timeout still applies
    except ImportError:
        pass


def main() -> None:
    workdir = sys.argv[1]
    cpu_s = int(os.environ.get("SANDBOX_CPU_S", "30"))
    mem_mb = int(os.environ.get("SANDBOX_MEM_MB", "1024"))
    _limits(cpu_s, mem_mb)
    code = sys.stdin.read()
    real_stdout = sys.stdout

    import numpy as np
    import pandas as pd

    dfs = {}
    for f in sorted(os.listdir(workdir)):
        if f.endswith(".parquet"):
            dfs[f[: -len(".parquet")]] = pd.read_parquet(os.path.join(workdir, f))
    # warm up modules user code commonly touches, before the hook goes on
    import math, statistics, datetime, collections, itertools, re  # noqa: F401,E401

    allowed_roots = tuple(
        os.path.realpath(p) for p in {sys.prefix, sys.base_prefix, sys.exec_prefix, os.path.dirname(os.__file__)}
    )
    blocked_events = (
        "socket.", "subprocess.", "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.fork",
        "os.kill", "os.remove", "os.unlink", "os.rename", "os.rmdir", "os.mkdir", "os.chmod",
        "os.chown", "os.listdir", "os.scandir", "os.chdir", "os.truncate", "os.symlink", "os.link",
        "shutil.", "ctypes.", "sys.addaudithook", "urllib.", "http.", "ftplib.", "smtplib.",
        "webbrowser.", "winreg.", "msvcrt.", "pty.", "glob.",
    )
    blocked_modules = {"socket", "subprocess", "ctypes", "urllib", "http", "requests", "httpx",
                       "multiprocessing", "asyncio", "ftplib", "smtplib", "telnetlib", "pty",
                       "shutil", "webbrowser", "pickle", "marshal", "importlib.util", "signal"}

    def hook(event, args):
        if event.startswith(blocked_events):
            raise PermissionError(f"Sandbox: '{event}' is not allowed")
        if event == "import":
            mod = (args[0] or "").split(".")[0]
            if mod in blocked_modules or args[0] in blocked_modules:
                raise PermissionError(f"Sandbox: importing '{args[0]}' is not allowed")
        elif event == "open":
            path, mode = args[0], args[1]
            if isinstance(path, int):
                return
            if mode and any(c in str(mode) for c in "wax+"):
                raise PermissionError("Sandbox: writing files is not allowed")
            real = os.path.realpath(str(path))
            if not real.startswith(allowed_roots):
                raise PermissionError("Sandbox: reading files is not allowed")
        elif event in ("compile", "exec"):
            return

    # Modules already imported by pandas would be served from the cache without
    # an "import" audit event, so evict them; existing references keep working.
    for name in list(sys.modules):
        if name.split(".")[0] in blocked_modules or name in blocked_modules:
            del sys.modules[name]

    sys.addaudithook(hook)

    buf = io.StringIO()
    result = {"ok": True, "stdout": "", "error": None}
    env = {"__name__": "__sandbox__", "pd": pd, "np": np, "dfs": dfs}
    for k, v in dfs.items():
        env[k] = v  # also expose each frame by its own name, e.g. q3 or parts_sales
    try:
        sys.stdout = buf
        exec(compile(code, "<analysis>", "exec"), env)
    except BaseException as e:  # noqa: BLE001 - report everything back to the agent
        tb = traceback.format_exception(type(e), e, e.__traceback__)
        # keep only frames from the user's code
        user = [line for line in tb if "<analysis>" in line or not line.startswith("  File")]
        result["ok"] = False
        result["error"] = "".join(user)[-3000:]
    finally:
        sys.stdout = real_stdout
    out = buf.getvalue()
    if len(out) > MAX_OUT:
        out = out[:MAX_OUT] + f"\n... [output truncated, {len(out) - MAX_OUT} more characters]"
    result["stdout"] = out
    real_stdout.write(json.dumps(result) + "\n")
    real_stdout.flush()


if __name__ == "__main__":
    main()

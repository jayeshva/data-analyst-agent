"""Loads uploaded files (CSV, Excel, JSON, Parquet, SQLite, ... see loaders.py) into an
in-memory DuckDB database and runs guarded, read-only queries against it.

A DataStore is created once per conversation. All files are loaded in the
constructor; afterwards external access is switched off and the configuration
is locked, so even a query that slipped past the SQL guard could not read
files, reach the network or change settings.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import pandas as pd

from .config import SETTINGS
from .loaders import LoadedTable, LoadError, load_file
from .sql_guard import SQLGuardError, check_select


class QueryError(RuntimeError):
    pass


@dataclass
class QueryResult:
    id: str
    sql: str
    df: pd.DataFrame
    total_rows: int
    elapsed_s: float

    @property
    def truncated(self) -> bool:
        return self.total_rows > len(self.df)


def table_name_for(path: str | Path) -> str:
    stem = Path(path).stem.lower()
    name = re.sub(r"[^a-z0-9_]", "_", stem).strip("_") or "data"
    return f"t_{name}" if name[0].isdigit() else name


@dataclass
class DataStore:
    paths: list[Path]
    con: duckdb.DuckDBPyConnection = field(init=False, repr=False)
    files: dict[str, Path] = field(default_factory=dict, init=False)  # table name -> source file
    sources: dict[str, LoadedTable] = field(default_factory=dict, init=False)
    results: dict[str, QueryResult] = field(default_factory=dict, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    @classmethod
    def from_files(cls, paths: list[str | Path]) -> "DataStore":
        checked = []
        for p in paths:
            p = Path(p)
            size_mb = p.stat().st_size / 1e6
            if size_mb > SETTINGS.max_upload_mb:
                raise ValueError(f"{p.name} is {size_mb:.0f} MB; the limit is {SETTINGS.max_upload_mb} MB.")
            checked.append(p)
        return cls(checked)

    from_csvs = from_files  # backwards-compatible name

    def __post_init__(self) -> None:
        self.con = duckdb.connect(":memory:")
        taken: set[str] = set()
        for path in self.paths:
            try:
                loaded = load_file(self.con, path, taken, SETTINGS.max_rows)
            except LoadError:
                raise
            except Exception as e:  # noqa: BLE001 - any reader failure becomes a readable message
                raise LoadError(f"Could not read {path.name}: {e}") from e
            for t in loaded:
                self.files[t.table] = path
                self.sources[t.table] = t
        # Defence in depth: no file/network access, no setting changes from here on.
        self.con.execute("SET enable_external_access = false")
        self.con.execute("SET lock_configuration = true")

    # ------------------------------------------------------------------
    @property
    def tables(self) -> list[str]:
        return list(self.files)

    def run_select(self, sql: str, timeout_s: float | None = None, max_rows: int | None = None,
                   rid: str | None = None) -> QueryResult:
        """Guard, execute with a timeout, and register the result as q1, q2, ... (or `rid`)."""
        timeout_s = timeout_s or SETTINGS.sql_timeout_s
        max_rows = max_rows or SETTINGS.max_result_rows
        try:
            clean = check_select(sql, set(self.tables))
        except SQLGuardError as e:
            raise QueryError(str(e)) from e

        with self._lock:
            timer = threading.Timer(timeout_s, self.con.interrupt)
            start = time.perf_counter()
            timer.start()
            try:
                cur = self.con.execute(clean)
                rows = cur.fetchmany(max_rows + 1)  # streams; keeps the query's own ORDER BY
                df = pd.DataFrame(rows, columns=[d[0] for d in cur.description])
            except duckdb.InterruptException as e:
                raise QueryError(f"Query timed out after {timeout_s:.0f}s. Aggregate more or filter first.") from e
            except duckdb.Error as e:
                raise QueryError(f"{type(e).__name__}: {e}") from e
            finally:
                timer.cancel()
            elapsed = time.perf_counter() - start

        total = len(df)
        if total > max_rows:
            df = df.head(max_rows)
            total = max_rows + 1  # "more than max_rows"
        rid = rid or f"q{len(self.results) + 1}"
        res = QueryResult(rid, clean, df, total, elapsed)
        self.results[rid] = res
        return res

    # ------------------------------------------------------------------
    def table_df_head(self, table: str, n: int = 10) -> pd.DataFrame:
        if table not in self.files:
            raise KeyError(table)
        with self._lock:
            return self.con.execute(f'SELECT * FROM "{table}" LIMIT {int(n)}').fetchdf()

    def replay(self, queries: list[dict]) -> None:
        """Re-create saved results (q1, q2, ...) when a conversation is reopened."""
        for q in queries:
            if q["id"] in self.results:
                continue
            try:
                self.run_select(q["sql"], rid=q["id"])
            except QueryError:
                pass  # the data changed or the query no longer runs; that id is simply gone

    def query_log(self) -> list[dict]:
        return [{"id": r.id, "sql": r.sql} for r in self.results.values()]

    def profile(self) -> dict:
        out = {}
        for t in self.tables:
            p = profile_table(self.con, t)
            src = self.sources.get(t)
            if src:
                p["source"] = src.source
                p["notes"] = src.notes
                for c in p["columns"]:
                    if c["name"] in src.renamed:
                        c["original"] = src.renamed[c["name"]]
            out[t] = p
        return out


# ----------------------------------------------------------------------
# Profiling (deterministic, no LLM)
# ----------------------------------------------------------------------
def profile_table(con: duckdb.DuckDBPyConnection, table: str) -> dict:
    cols = con.execute(f'DESCRIBE "{table}"').fetchall()
    n_rows = con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
    columns = []
    for name, dtype, *_ in cols:
        q = f'"{name}"'
        nulls, distinct = con.execute(
            f'SELECT COUNT(*) - COUNT({q}), COUNT(DISTINCT {q}) FROM "{table}"'
        ).fetchone()
        info: dict = {"name": name, "type": dtype, "nulls": int(nulls),
                      "null_pct": round(100 * nulls / n_rows, 2) if n_rows else 0.0,
                      "distinct": int(distinct)}
        kind = _kind(dtype)
        info["kind"] = kind
        if kind in ("number", "date"):
            lo, hi = con.execute(f'SELECT MIN({q}), MAX({q}) FROM "{table}"').fetchone()
            info["min"], info["max"] = _plain(lo), _plain(hi)
            if kind == "number":
                info["mean"] = _plain(con.execute(f'SELECT AVG({q}) FROM "{table}"').fetchone()[0])
        if kind == "nested":
            pass
        elif kind in ("text", "bool") and distinct <= 30:
            top = con.execute(
                f'SELECT {q}, COUNT(*) c FROM "{table}" WHERE {q} IS NOT NULL GROUP BY 1 ORDER BY c DESC LIMIT 12'
            ).fetchall()
            info["values"] = [str(v) for v, _ in top]
        elif kind == "text":
            ex = con.execute(f'SELECT DISTINCT {q} FROM "{table}" WHERE {q} IS NOT NULL LIMIT 3').fetchall()
            info["examples"] = [str(v[0]) for v in ex]
        columns.append(info)
    return {"table": table, "rows": int(n_rows), "columns": columns}


def _kind(dtype: str) -> str:
    d = dtype.upper()
    if d.startswith(("DATE", "TIMESTAMP", "TIME")):
        return "date"
    if d == "BOOLEAN":
        return "bool"
    if d.startswith(("STRUCT", "MAP", "UNION")) or d.endswith("]"):
        return "nested"
    if any(d.startswith(x) for x in ("INT", "BIGINT", "SMALLINT", "TINYINT", "HUGEINT", "DOUBLE",
                                       "FLOAT", "DECIMAL", "REAL", "UBIGINT", "UINTEGER")):
        return "number"
    return "text"


def _plain(v):
    if v is None:
        return None
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if isinstance(v, float):
        return round(v, 4)
    return v


def profile_summary(profile: dict) -> str:
    """One short, human-readable paragraph per table (shown in the UI)."""
    parts = []
    for p in profile.values():
        dates = [c for c in p["columns"] if c["kind"] == "date"]
        cats = [c for c in p["columns"] if c["kind"] == "text" and 2 <= c["distinct"] <= 30]
        ids = [c for c in p["columns"] if c["kind"] == "text" and c["distinct"] > 30 and c["name"].endswith("_id")]
        s = f"**{p['table']}**: {p['rows']:,} rows, {len(p['columns'])} columns"
        if p.get("source") and p["source"] != p["table"]:
            s += f" (from {p['source']})"
        if dates and dates[0].get("min") and dates[0].get("max"):
            d = dates[0]
            s += f", from {str(d['min'])[:10]} to {str(d['max'])[:10]} ({d['name']})"
        bits = [f"{c['distinct']} {c['name']} values" for c in cats[:3]]
        bits += [f"{c['distinct']:,} distinct {c['name']}" for c in ids[:2]]
        if bits:
            s += "; " + ", ".join(bits)
        gaps = [f"{c['name']} ({c['null_pct']}% missing)" for c in p["columns"] if c["nulls"]]
        if gaps:
            s += ". Missing values: " + ", ".join(gaps)
        parts.append(s + ".")
    return "\n\n".join(parts)


def profile_for_model(profile: dict, max_cols: int = 120) -> str:
    """Compact schema + stats block placed in the system prompt."""
    lines = []
    for p in profile.values():
        src = f", from {p['source']}" if p.get("source") else ""
        lines.append(f"TABLE {p['table']} ({p['rows']:,} rows{src})")
        for n in p.get("notes", []):
            lines.append(f"  note: {n}")
        for c in p["columns"][:max_cols]:
            s = f"  - {c['name']} {c['type']}"
            if c.get("original"):
                s += f' (originally "{c["original"]}")'
            if c["nulls"]:
                s += f", {c['null_pct']}% null"
            if "min" in c:
                s += f", range [{c['min']} .. {c['max']}]"
            if "values" in c:
                s += f", values: {', '.join(v[:60] for v in c['values'])}"
            elif "examples" in c:
                s += f", {c['distinct']:,} distinct, e.g. {', '.join(e[:60] for e in c['examples'])}"
            lines.append(s)
        extra = p["columns"][max_cols:]
        if extra:
            lines.append(f"  ... and {len(extra)} more columns: {', '.join(c['name'] for c in extra)}")
    return "\n".join(lines)

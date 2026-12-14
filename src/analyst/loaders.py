"""Load almost any tabular file into DuckDB tables.

Supported: CSV/TSV/TXT/PSV (any delimiter, compressed .gz/.zst too), Excel (.xlsx/.xlsm/.xls,
one table per non-empty sheet), JSON (array of records, nested objects, or several record
lists in one document), JSON Lines, Parquet, Feather/Arrow, SQLite databases (every table)
and XML.

Whatever the structure, every source ends up as flat tables with clean snake_case
column names, so the agent can query them with plain SQL:
- nested JSON objects are flattened (customer.address.city -> customer_address_city),
  lists inside cells are kept as JSON text;
- Excel sheets with title rows above the header are detected and skipped;
- text columns that are really numbers ("$1,234", "12%") or dates are converted.
Original column names are kept in `LoadedTable.renamed` so the profile can show them.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import pandas as pd

DELIMITED = {".csv", ".tsv", ".txt", ".psv", ".dat", ".tab"}
EXCEL = {".xlsx", ".xlsm", ".xls"}
JSON = {".json"}
JSONL = {".jsonl", ".ndjson"}
PARQUET = {".parquet", ".pq"}
FEATHER = {".feather", ".arrow", ".ipc"}
SQLITE = {".sqlite", ".sqlite3", ".db"}
XML = {".xml"}
COMPRESSED = {".gz", ".zst", ".bz2"}

SUPPORTED = sorted(DELIMITED | EXCEL | JSON | JSONL | PARQUET | FEATHER | SQLITE | XML)


class LoadError(ValueError):
    pass


@dataclass
class LoadedTable:
    table: str
    source: str  # file name (and sheet / key / table inside it)
    rows: int = 0
    renamed: dict[str, str] = field(default_factory=dict)  # new name -> original name
    notes: list[str] = field(default_factory=list)


def file_kind(path: Path) -> str | None:
    suffixes = [s.lower() for s in path.suffixes]
    if suffixes and suffixes[-1] in COMPRESSED:
        suffixes = suffixes[:-1]
    ext = suffixes[-1] if suffixes else ""
    for kind, exts in (("delimited", DELIMITED), ("excel", EXCEL), ("json", JSON), ("jsonl", JSONL),
                       ("parquet", PARQUET), ("feather", FEATHER), ("sqlite", SQLITE), ("xml", XML)):
        if ext in exts:
            return kind
    return None


# ----------------------------------------------------------------------
# Names
# ----------------------------------------------------------------------
def snake(name: str, fallback: str = "col") -> str:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(name).strip())  # camelCase -> camel_Case
    s = re.sub(r"[^0-9a-zA-Z]+", "_", s).strip("_").lower()
    if not s:
        s = fallback
    return f"c_{s}" if s[0].isdigit() else s


def unique(name: str, taken: set[str]) -> str:
    out, i = name, 2
    while out in taken:
        out, i = f"{name}_{i}", i + 1
    taken.add(out)
    return out


def clean_columns(cols: list) -> tuple[list[str], dict[str, str]]:
    taken: set[str] = set()
    new, renamed = [], {}
    for i, c in enumerate(cols):
        orig = "" if c is None or (isinstance(c, float) and pd.isna(c)) else str(c)
        if orig.startswith("Unnamed:"):
            orig = ""
        n = unique(snake(orig, f"column_{i + 1}"), taken)
        new.append(n)
        if orig and orig != n:
            renamed[n] = orig
    return new, renamed


# ----------------------------------------------------------------------
# Frame clean-up (used for every source read through pandas)
# ----------------------------------------------------------------------
_NUMERIC_JUNK = re.compile(r"[\s,$€£₹¥%]")


def _jsonify(v):
    if isinstance(v, (list, dict)):
        return json.dumps(v, default=str, ensure_ascii=False)
    return v


def tidy_frame(df: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, str], list[str]]:
    df = df.copy()
    df = df.dropna(how="all").dropna(axis=1, how="all")
    cols, renamed = clean_columns(list(df.columns))
    df.columns = cols
    notes: list[str] = []
    for c in df.columns:
        s = df[c]
        if not (pd.api.types.is_object_dtype(s) or pd.api.types.is_string_dtype(s)):
            continue
        if s.map(lambda v: isinstance(v, (list, dict))).any():
            df[c] = s.map(_jsonify)
            notes.append(f"{c} holds nested lists/objects stored as JSON text")
            continue
        conv = _maybe_numeric(s)
        if conv is not None:
            df[c] = conv
            continue
        conv = _maybe_datetime(s)
        if conv is not None:
            df[c] = conv
    return df.reset_index(drop=True), renamed, notes


def _maybe_numeric(s: pd.Series) -> pd.Series | None:
    vals = s.dropna()
    if vals.empty or not vals.map(lambda v: isinstance(v, (str, int, float)) and not isinstance(v, bool)).all():
        return None
    text = s.astype("string").str.strip()
    present = s.notna() & (text != "").fillna(False)
    if not present.any() or text[present].str.match(r"^0\d").any():  # IDs / zip codes keep leading zeros
        return None
    neg = text.str.match(r"^\(.*\)$").fillna(False)  # accounting negatives: (1,234)
    nums = pd.to_numeric(text.str.replace(_NUMERIC_JUNK, "", regex=True).str.strip("()"), errors="coerce")
    if nums[present].notna().mean() < 0.98:
        return None
    nums = nums.where(~neg, -nums)
    return nums.where(present).astype("float64")


def _maybe_datetime(s: pd.Series) -> pd.Series | None:
    vals = s.dropna().astype(str).str.strip()
    vals = vals[vals != ""]
    if vals.empty or not vals.str.contains(r"\d").all() or vals.str.len().max() > 40:
        return None
    if not vals.str.contains(r"[-/.:\s]|^\d{8}$").all():  # plain integers are not dates
        return None
    try:
        parsed = pd.to_datetime(vals, errors="coerce", format="mixed")
    except (ValueError, TypeError):
        return None
    if parsed.notna().mean() < 0.98:
        return None
    return pd.to_datetime(s.where(s.astype(str).str.strip() != ""), errors="coerce", format="mixed")


# ----------------------------------------------------------------------
# Readers -> list of (suffix, DataFrame) or direct DuckDB loads
# ----------------------------------------------------------------------
def _excel_frames(path: Path) -> list[tuple[str, pd.DataFrame]]:
    sheets = pd.read_excel(path, sheet_name=None, header=None)
    out = []
    for name, raw in sheets.items():
        raw = raw.dropna(how="all").dropna(axis=1, how="all")
        if raw.empty:
            continue
        hdr = _header_row(raw)
        df = raw.iloc[hdr + 1:].copy()
        df.columns = list(raw.iloc[hdr])
        out.append((str(name), df))
    return out


def _header_row(raw: pd.DataFrame) -> int:
    """First row (of the first 15) that looks like a header: mostly text, nearly full width."""
    width = raw.shape[1]
    for i in range(min(15, len(raw))):
        row = raw.iloc[i]
        filled = row.notna().sum()
        texts = sum(isinstance(v, str) for v in row if pd.notna(v))
        if filled >= max(1, 0.6 * width) and texts >= 0.8 * filled:
            return i
    return 0


def _json_frames(path: Path) -> list[tuple[str, pd.DataFrame]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError:
        # maybe JSON Lines with a .json extension
        return [("", pd.json_normalize(_read_jsonl(path), sep="_"))]
    return _records_from(data)


def _read_jsonl(path: Path) -> list:
    rows = []
    with path.open(encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _records_from(data, prefix: str = "") -> list[tuple[str, pd.DataFrame]]:
    """Find the record lists in any JSON shape."""
    if isinstance(data, list):
        if data and all(isinstance(r, dict) for r in data):
            return [(prefix, pd.json_normalize(data, sep="_"))]
        return [(prefix, pd.DataFrame({"value": [_jsonify(v) for v in data]}))]
    if isinstance(data, dict):
        lists = {k: v for k, v in data.items() if isinstance(v, list) and v and all(isinstance(r, dict) for r in v)}
        if lists:  # e.g. {"meta": {...}, "orders": [...], "customers": [...]}
            out = []
            for k, v in lists.items():
                out += _records_from(v, f"{prefix}_{k}" if prefix else k)
            return out
        nested = {k: v for k, v in data.items() if isinstance(v, dict)}
        if nested and all(isinstance(v, dict) for v in data.values()) and len(data) > 1:
            # {"id1": {...}, "id2": {...}} -> one row per key
            rows = [{"key": k, **v} for k, v in data.items()]
            return [(prefix, pd.json_normalize(rows, sep="_"))]
        return [(prefix, pd.json_normalize([data], sep="_"))]
    return [(prefix, pd.DataFrame({"value": [data]}))]


def _sqlite_frames(path: Path) -> list[tuple[str, pd.DataFrame]]:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') "
                                           "AND name NOT LIKE 'sqlite_%'")]
        return [(n, pd.read_sql_query(f'SELECT * FROM "{n}"', con)) for n in names]
    finally:
        con.close()


def _delimited_frame(path: Path) -> pd.DataFrame:
    last: Exception | None = None
    for enc in ("utf-8-sig", "latin-1"):
        try:
            return pd.read_csv(path, sep=None, engine="python", encoding=enc, on_bad_lines="skip")
        except (UnicodeDecodeError, pd.errors.ParserError) as e:
            last = e
    raise LoadError(f"Could not parse {path.name}: {last}")


# ----------------------------------------------------------------------
def load_file(con: duckdb.DuckDBPyConnection, path: Path, taken: set[str], max_rows: int) -> list[LoadedTable]:
    kind = file_kind(path)
    if kind is None:
        raise LoadError(f"{path.name}: unsupported file type. Supported: {', '.join(SUPPORTED)}.")
    base = snake(re.sub(r"(\.[A-Za-z0-9]+)+$", "", path.name), "data")

    if kind in ("delimited", "parquet"):
        table = unique(base, taken)
        try:
            reader = "read_parquet(?)" if kind == "parquet" else "read_csv_auto(?, header=true, sample_size=-1)"
            con.execute(f'CREATE TABLE "{table}" AS SELECT * FROM {reader}', [str(path)])
        except duckdb.Error:
            if kind == "parquet":
                raise
            taken.discard(table)
            return _from_frames(con, path, [("", _delimited_frame(path))], base, taken, max_rows)
        return [_finish_duckdb_table(con, table, path.name, max_rows)]

    if kind == "excel":
        frames = _excel_frames(path)
    elif kind == "json":
        frames = _json_frames(path)
    elif kind == "jsonl":
        frames = [("", pd.json_normalize(_read_jsonl(path), sep="_"))]
    elif kind == "feather":
        frames = [("", pd.read_feather(path))]
    elif kind == "sqlite":
        frames = _sqlite_frames(path)
    else:
        frames = [("", pd.read_xml(path, parser="etree"))]
    if not frames:
        raise LoadError(f"{path.name}: no tables found.")
    return _from_frames(con, path, frames, base, taken, max_rows)


def _from_frames(con, path: Path, frames, base: str, taken: set[str], max_rows: int) -> list[LoadedTable]:
    out = []
    multi = len(frames) > 1
    for part, df in frames:
        if df is None or df.empty:
            continue
        if len(df) > max_rows:
            raise LoadError(f"{path.name}{' / ' + part if part else ''} has {len(df):,} rows; the limit is {max_rows:,}.")
        df, renamed, notes = tidy_frame(df)
        name = unique(snake(f"{base}_{part}" if multi or (part and part != base) else base, "data"), taken)
        con.register("_incoming", df)
        try:
            con.execute(f'CREATE TABLE "{name}" AS SELECT * FROM _incoming')
        finally:
            con.unregister("_incoming")
        src = f"{path.name} / {part}" if part else path.name
        out.append(LoadedTable(name, src, len(df), renamed, notes))
    if not out:
        raise LoadError(f"{path.name}: the file has no rows.")
    return out


def _finish_duckdb_table(con, table: str, source: str, max_rows: int) -> LoadedTable:
    """Clean names and convert text columns that hold numbers, for tables DuckDB read directly."""
    n = con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
    if n > max_rows:
        raise LoadError(f"{source} has {n:,} rows; the limit is {max_rows:,}.")
    if n == 0:
        raise LoadError(f"{source}: the file has no rows.")
    cols = con.execute(f'DESCRIBE "{table}"').fetchall()
    names, renamed = clean_columns([c[0] for c in cols])
    selects, changed = [], False
    for (orig, dtype, *_), new in zip(cols, names):
        q = '"' + orig.replace('"', '""') + '"'
        expr = _numeric_text_expr(con, table, q) if dtype.upper() == "VARCHAR" else None
        changed = changed or expr is not None or new != orig
        selects.append(f'{expr or q} AS "{new}"')
    if changed:
        con.execute(f'CREATE OR REPLACE TABLE "{table}" AS SELECT {", ".join(selects)} FROM "{table}"')
    return LoadedTable(table, source, int(n), renamed)


def _numeric_text_expr(con, table: str, q: str) -> str | None:
    """'$1,234.50', '12%', '(300)' stored as text -> DOUBLE, when at least 98% of values parse."""
    cleaned = (f"regexp_replace(regexp_replace(trim({q}), '^\\((.*)\\)$', '-\\1'), '[\\s,$€£₹¥%]', '', 'g')")
    total, ok, zeros = con.execute(
        f'SELECT COUNT({q}) FILTER (WHERE trim({q}) <> \'\'), '
        f'COUNT(TRY_CAST({cleaned} AS DOUBLE)) FILTER (WHERE trim({q}) <> \'\'), '
        f'COUNT(*) FILTER (WHERE regexp_matches(trim({q}), \'^0[0-9]\')) FROM "{table}"'
    ).fetchone()
    if total and not zeros and ok / total >= 0.98:  # leading zeros = an ID or code, keep as text
        return f"TRY_CAST(NULLIF({cleaned}, '') AS DOUBLE)"
    return None

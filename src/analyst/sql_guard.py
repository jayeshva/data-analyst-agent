"""Read-only SQL guard.

Layer 1 of 2 (layer 2: DuckDB runs with external access disabled and its
configuration locked, see datastore.py). A query is accepted only if:

* it parses as exactly one statement,
* that statement is a SELECT (optionally with CTEs / UNION / INTERSECT / EXCEPT),
* it contains no write, DDL, PRAGMA, SET, COPY, ATTACH or similar node,
* it calls no file, network or system function, and
* every table it reads is one of the loaded tables or one of its own CTEs.
"""

from __future__ import annotations

import sqlglot
from sqlglot import exp


class SQLGuardError(ValueError):
    """Raised when a query is not an allowed read-only SELECT."""


_FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = tuple(
    getattr(exp, name)
    for name in (
        "Insert", "Update", "Delete", "Merge", "Create", "Drop", "Alter", "TruncateTable",
        "Command", "Pragma", "Set", "Copy", "Attach", "Detach", "Use", "Transaction",
        "Commit", "Rollback", "Grant", "Into", "LoadData", "Export", "Install",
    )
    if hasattr(exp, name)
)

# Lower-cased function names that touch files, network, extensions or settings.
_FORBIDDEN_FUNCS = {
    "read_csv", "read_csv_auto", "read_parquet", "parquet_scan", "read_json", "read_json_auto",
    "read_json_objects", "read_ndjson", "read_text", "read_blob", "glob", "sniff_csv",
    "parquet_metadata", "parquet_schema", "iceberg_scan", "delta_scan", "sqlite_scan",
    "postgres_scan", "mysql_scan", "httpfs", "load", "install", "getenv", "current_setting",
    "duckdb_settings", "duckdb_extensions", "duckdb_secrets", "pragma", "query", "query_table",
    "read_xlsx", "st_read", "csv_scan", "write_csv", "copy",
}


def _func_name(node: exp.Func) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.this).lower()
    return node.sql_name().lower()


def check_select(sql: str, allowed_tables: set[str]) -> str:
    """Return the normalised query if it is allowed, else raise SQLGuardError."""
    text = sql.strip().rstrip(";").strip()
    if not text:
        raise SQLGuardError("Empty query.")
    try:
        statements = sqlglot.parse(text, read="duckdb")
    except sqlglot.errors.ParseError as e:
        raise SQLGuardError(f"Could not parse SQL: {e}") from e
    statements = [s for s in statements if s is not None]
    if len(statements) != 1:
        raise SQLGuardError("Exactly one statement is allowed per call.")
    tree = statements[0]

    if not isinstance(tree, (exp.Select, exp.Union, exp.Intersect, exp.Except, exp.Subquery)):
        raise SQLGuardError(f"Only SELECT queries are allowed (got {tree.key.upper()}).")

    allowed = {t.lower() for t in allowed_tables}
    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}

    for node in tree.walk():
        if isinstance(node, _FORBIDDEN_NODES):
            raise SQLGuardError(f"{node.key.upper()} is not allowed; the data is read-only.")
        if isinstance(node, exp.Func) and _func_name(node) in _FORBIDDEN_FUNCS:
            raise SQLGuardError(f"Function {_func_name(node)}() is not allowed.")
        if isinstance(node, exp.Table):
            if not isinstance(node.this, exp.Identifier):
                # table functions such as FROM read_csv('x') or FROM range(10)
                inner = node.this
                if isinstance(inner, exp.Func) and _func_name(inner) in _FORBIDDEN_FUNCS:
                    raise SQLGuardError(f"Function {_func_name(inner)}() is not allowed.")
                continue
            if node.args.get("db") or node.args.get("catalog"):
                raise SQLGuardError("Schema- or database-qualified table names are not allowed.")
            name = node.name.lower()
            if name not in allowed and name not in cte_names:
                raise SQLGuardError(
                    f"Unknown table '{node.name}'. Available tables: {', '.join(sorted(allowed))}."
                )
    return text

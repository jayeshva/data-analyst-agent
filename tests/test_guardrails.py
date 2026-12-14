import pandas as pd
import pytest

from analyst.datastore import DataStore, QueryError
from analyst.sandbox import run_python
from analyst.sql_guard import SQLGuardError, check_select

TABLES = {"sales"}


@pytest.mark.parametrize("sql", [
    "SELECT * FROM sales",
    "select region, sum(revenue) from sales group by 1 order by 2 desc;",
    "WITH t AS (SELECT region, revenue FROM sales) SELECT region FROM t",
    "SELECT region FROM sales UNION ALL SELECT region FROM sales",
    "SELECT * FROM (SELECT region FROM sales) s",
    "SELECT * FROM range(5)",
])
def test_allows_selects(sql):
    check_select(sql, TABLES)


@pytest.mark.parametrize("sql", [
    "DROP TABLE sales",
    "DELETE FROM sales",
    "UPDATE sales SET revenue = 0",
    "INSERT INTO sales VALUES (1)",
    "CREATE TABLE x AS SELECT * FROM sales",
    "SELECT 1; DROP TABLE sales",
    "COPY sales TO '/tmp/out.csv'",
    "ATTACH '/tmp/x.db'",
    "PRAGMA database_list",
    "SET enable_external_access = true",
    "INSTALL httpfs",
    "SELECT * FROM read_csv_auto('/etc/passwd')",
    "SELECT * FROM '/etc/passwd'",
    "SELECT * FROM read_parquet('s3://bucket/x.parquet')",
    "SELECT getenv('ANTHROPIC_API_KEY')",
    "SELECT * FROM other_table",
    "SELECT * FROM main.sales",
    "",
])
def test_blocks_everything_else(sql):
    with pytest.raises(SQLGuardError):
        check_select(sql, TABLES)


def test_datastore_is_locked_down(sales_csv):
    store = DataStore.from_csvs([sales_csv])
    # Even if a query slipped past the guard, DuckDB itself refuses file access
    # and refuses to re-enable it.
    with pytest.raises(Exception):
        store.con.execute("SELECT * FROM read_csv_auto('/etc/hosts')")
    with pytest.raises(Exception):
        store.con.execute("SET enable_external_access = true")


def test_query_results_are_registered(sales_csv):
    store = DataStore.from_csvs([sales_csv])
    r1 = store.run_select("SELECT region, SUM(revenue) AS rev FROM sales GROUP BY 1 ORDER BY rev DESC")
    assert r1.id == "q1" and list(r1.df.region) == ["Midwest", "West"]
    with pytest.raises(QueryError, match="not found"):
        store.run_select("SELECT nope FROM sales")
    assert store.run_select("SELECT 1 AS x").id == "q2"


def test_result_row_cap(sales_csv):
    store = DataStore.from_csvs([sales_csv])
    r = store.run_select("SELECT * FROM range(100)", max_rows=10)
    assert len(r.df) == 10 and r.truncated


@pytest.mark.parametrize("code,needle", [
    ("import socket", "not allowed"),
    ("import urllib.request", "not allowed"),
    ("import subprocess", "not allowed"),
    ("import os; os.system('echo hi')", "not allowed"),
    ("open('out.txt', 'w').write('x')", "writing files"),
    ("print(open('/etc/hosts').read())", "reading files"),
    ("import os; os.listdir('/')", "not allowed"),
    ("q1.to_csv('/tmp/leak.csv')", "writing files"),
])
def test_sandbox_blocks(code, needle):
    r = run_python(code, {"q1": pd.DataFrame({"a": [1]})}, timeout_s=15)
    assert not r.ok and needle in r.error


def test_sandbox_runs_analysis_and_hides_secrets(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    code = "import os\nprint(round(q1.a.mean(), 2), dfs['q1'].shape)\nprint(os.environ.get('ANTHROPIC_API_KEY'))"
    r = run_python(code, {"q1": pd.DataFrame({"a": [1, 2, 4]})}, timeout_s=15)
    assert r.ok, r.error
    assert "2.33 (3, 1)" in r.stdout and "sk-secret" not in r.stdout


def test_sandbox_timeout():
    r = run_python("while True: pass", {}, timeout_s=2)
    assert not r.ok and "Timed out" in r.error

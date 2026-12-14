"""Loading many file shapes, the agent's HTML reports, and saved conversations (no network)."""

import json
import sqlite3

import pandas as pd

from analyst.agent import AnalystAgent
from analyst.datastore import DataStore
from analyst.html_report import build_agent_report, sanitize_html, visible_text
from analyst.tools import ToolBox
from test_agent_loop import FakeClient, resp, text, tool


# ---------------------------------------------------------------- loaders
def test_excel_sheets_title_rows_and_messy_numbers(tmp_path):
    p = tmp_path / "Budget 2025.xlsx"
    with pd.ExcelWriter(p) as w:
        pd.DataFrame([["Quarterly budget", None, None], [None, None, None],
                      ["Cost Centre", "Q1 Spend", "Zip"], ["Ops", "$1,200.50", "00123"], ["IT", "(300)", "00456"]]
                     ).to_excel(w, sheet_name="Spend", header=False, index=False)
        pd.DataFrame({"Name": ["A", "B"], "Joined": ["2024-01-05", "2024-03-09"]}).to_excel(w, sheet_name="Staff", index=False)
    store = DataStore.from_files([p])
    assert set(store.tables) == {"budget_2025_spend", "budget_2025_staff"}
    df = store.run_select("SELECT * FROM budget_2025_spend ORDER BY cost_centre").df
    assert list(df.columns) == ["cost_centre", "q1_spend", "zip"]
    assert df.q1_spend.tolist() == [-300.0, 1200.5] and df.zip.tolist() == ["00456", "00123"]
    prof = store.profile()
    assert prof["budget_2025_spend"]["source"] == "Budget 2025.xlsx / Spend"
    assert any(c.get("original") == "Q1 Spend" for c in prof["budget_2025_spend"]["columns"])
    assert prof["budget_2025_staff"]["columns"][1]["kind"] == "date"


def test_nested_json_several_record_lists(tmp_path):
    p = tmp_path / "shop.json"
    p.write_text(json.dumps({
        "meta": {"exported": "2025-01-01"},
        "orders": [{"id": 1, "customer": {"name": "A", "address": {"city": "Pune"}}, "items": [1, 2]},
                   {"id": 2, "customer": {"name": "B", "address": {"city": "Goa"}}, "items": []}],
        "customers": [{"name": "A"}, {"name": "B"}],
    }))
    store = DataStore.from_files([p])
    assert set(store.tables) == {"shop_orders", "shop_customers"}
    cols = store.run_select("SELECT * FROM shop_orders").df.columns.tolist()
    assert "customer_address_city" in cols and "items" in cols


def test_sqlite_and_semicolon_csv(tmp_path):
    db = tmp_path / "crm.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE deals (id INTEGER, amount REAL)")
    con.executemany("INSERT INTO deals VALUES (?, ?)", [(1, 10.5), (2, 20.0)])
    con.commit()
    con.close()
    csv = tmp_path / "EU export.csv"
    csv.write_text("Region;Total Sales\nNorth;1.234\nSouth;99\n")
    store = DataStore.from_files([db, csv])
    assert store.run_select("SELECT SUM(amount) AS s FROM crm_deals").df.s[0] == 30.5
    assert store.run_select("SELECT COUNT(*) AS n FROM eu_export").df.n[0] == 2


# ---------------------------------------------------------------- HTML reports
def test_sanitizer_strips_active_content():
    dirty = ('<html><head><link rel="stylesheet" href="https://x"><style>@import url(https://x);'
             'body{background:url(https://x/y.png)}</style></head><body onload="x()">'
             '<iframe src="https://x"></iframe><p style="background:url(javascript:x)">hi</p>'
             '<a href="https://example.com">ok</a><svg><foreignObject><script>x</script></foreignObject></svg></body></html>')
    clean = sanitize_html(dirty)
    for bad in ("<link", "@import", "https://x", "onload", "<iframe", "javascript", "<script", "foreignobject"):
        assert bad not in clean.lower(), bad
    assert 'href="https://example.com"' in clean and "hi" in clean


def test_create_html_report_tool_fills_placeholders_and_checks_numbers(sales_csv):
    store = DataStore.from_files([sales_csv])
    box = ToolBox(store, evidence_texts=["q", ""])
    box.run("run_sql", {"purpose": "p", "sql": "SELECT region, SUM(revenue) AS revenue FROM sales GROUP BY 1 ORDER BY 1"})
    box.run("create_chart", {"result_id": "q1", "chart_type": "bar", "x": "region", "y": ["revenue"], "color": None,
                             "title": "Revenue by region", "y_label": None})
    bad = box.run("create_html_report", {"title": "T", "html": "<p>{{chart:c9}}</p>"})
    assert bad.is_error and "c9" in bad.content
    out = box.run("create_html_report", {"title": "T", "html": "<h1>Midwest $1,300; West grew 80%</h1>{{chart:c1}}{{table:q1}}"})
    assert not out.is_error and "80%" in out.content  # 80% was never queried -> reported back
    rep = box.html_reports["r1"]
    doc = build_agent_report(rep["html"], rep["title"], rep["assets"])
    assert doc.startswith("<!DOCTYPE html>") and "<svg" in doc and "var(--series-1" in doc and "<table>" in doc
    assert "80%" in visible_text(rep["html"]) and "{{" not in doc


def test_conversation_survives_restart_and_provider_switch(sales_csv):
    from langgraph.checkpoint.memory import InMemorySaver

    from analyst.graph import build_graph

    graph = build_graph(InMemorySaver())
    store = DataStore.from_files([sales_csv])
    first = FakeClient([
        resp(tool(1, "run_sql", purpose="t", sql="SELECT SUM(revenue) AS rev FROM sales")),
        resp(tool(2, "submit_report", answerable=True, headline="Total revenue was $2,250.",
                  drivers=[{"finding": "Revenue $2,250.", "evidence": ["q1"]}], caveats=[], next_questions=[], chart_ids=[])),
    ])
    a = AnalystAgent(store, client=first, graph=graph, thread_id="t1")
    a.run("Total revenue?")

    # "restart": a new agent object on the same thread restores history and q1
    second = FakeClient([resp(text("It was $2,250."), stop="end_turn")])
    b = AnalystAgent(DataStore.from_files([sales_csv]), client=second, graph=graph, thread_id="t1")
    res = b.run("Remind me?")
    assert res.stop == "text_only" and "q1" in b.store.results
    sent = second.calls[0]["messages"]
    # restored: question, run_sql call, its result, submit_report call, its result + the new question
    assert sent[0]["content"][0]["text"].startswith("Total revenue?") and len(sent) == 5
    assert [blk["type"] for blk in sent[-1]["content"]] == ["tool_result", "text"]
    assert len(b.state()["turns"]) == 2

    # switching provider adds a notice and hands the new model a recap
    b.switch_provider("anthropic", client=FakeClient([resp(text("ok"), stop="end_turn")]))
    turns = b.state()["turns"]
    assert turns[-1]["kind"] == "notice"
    third = b.llm.client
    b.run("And now?")
    first_msg = third.calls[0]["messages"][0]["content"][0]["text"]
    assert "Recap" in first_msg and "Total revenue?" in first_msg and "q1:" in first_msg and first_msg.endswith("And now?")

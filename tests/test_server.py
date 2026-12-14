"""HTTP API tests (fake Claude client, no network, conversations stored in a temp dir)."""

import json

import anthropic
import pytest
from fastapi.testclient import TestClient

from analyst import server
from analyst.conversations import ConversationManager
from test_agent_loop import FakeClient, resp, text, tool

SQL = ("SELECT region, SUM(revenue) FILTER (WHERE order_date BETWEEN '2025-04-01' AND '2025-06-30') AS q2, "
       "SUM(revenue) FILTER (WHERE order_date BETWEEN '2025-07-01' AND '2025-09-30') AS q3 "
       "FROM parts_sales GROUP BY 1 ORDER BY q3 - q2")

HTML = """<html><head><style>body{font-family:Georgia} :root{--series-1:#123456}</style>
<script>alert(1)</script></head><body><h1 onclick="steal()">Regional report</h1>
<p>The Midwest drove the decline.</p>{{chart:c1}}{{table:q1 limit=3}}
<img src="https://tracker.example/x.png"><a href="javascript:alert(1)">x</a></body></html>"""


@pytest.fixture
def client(monkeypatch, tmp_path):
    script = [
        resp(text("Plan: compare Q2 and Q3 by region."), tool(1, "run_sql", purpose="Q2 vs Q3 by region", sql=SQL)),
        resp(tool(2, "run_python", purpose="share", result_ids=["q1"], code="print(q1.region.iloc[0])"),
             tool(3, "create_chart", result_id="q1", chart_type="bar", x="region", y=["q2", "q3"],
                  color=None, title="Revenue by region, Q2 vs Q3 2025", y_label=None)),
        resp(tool(4, "create_html_report", title="Regional report", html=HTML)),
        resp(tool(5, "submit_report", answerable=True, headline="The Midwest drove the Q3 decline.",
                  drivers=[{"finding": "Midwest fell the most.", "evidence": ["q1"]}], caveats=[],
                  next_questions=["Which parts?"], chart_ids=["c1"], html_report_id="r1")),
    ]
    monkeypatch.setattr(anthropic, "Anthropic", lambda *a, **k: FakeClient(script))
    monkeypatch.setattr(server, "_manager", ConversationManager(tmp_path / "home"))
    return TestClient(server.app)


def _events(r):
    return [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]


def test_conversation_ask_report_and_persistence(client, tmp_path):
    demos = client.get("/api/demos").json()
    assert {d["id"] for d in demos} == {"parts_sales", "saas_subscriptions", "ecommerce_orders"}

    c = client.post("/api/conversations", json={"demo": "parts_sales", "provider": "anthropic"}).json()
    assert c["tables"][0]["rows"] == 47962 and c["questions"] and c["turns"] == []
    cid = c["id"]

    r = client.post(f"/api/conversations/{cid}/ask", json={"question": "Why did revenue drop in Q3?"})
    assert r.headers["content-type"].startswith("text/event-stream")
    evs = _events(r)
    kinds = [e["kind"] for e in evs]
    assert kinds[0] == "text" and "report" in kinds and "done" in kinds and kinds[-1] == "saved"

    sql_result = next(e for e in evs if e["kind"] == "tool_result" and e["name"] == "run_sql")
    assert sql_result["result"]["columns"] == ["region", "q2", "q3"] and sql_result["result"]["rows"][0][0] == "Midwest"
    html_ev = next(e for e in evs if e["kind"] == "tool_result" and e["name"] == "create_html_report")
    assert html_ev["html_report"]["id"] == "r1" and not html_ev["is_error"]
    done = next(e for e in evs if e["kind"] == "done")
    assert done["stop"] == "completed" and done["session_costs"]["USD"] > 0

    # the agent's own HTML: placeholders filled, dangerous parts stripped, served with a CSP
    page = client.get(f"/api/conversations/{cid}/html/r1")
    assert "script-src" not in page.headers["content-security-policy"]
    assert "default-src 'none'" in page.headers["content-security-policy"]
    body = page.text
    assert "<svg" in body and "Midwest" in body and "--series-1:#123456" in body
    assert "<script" not in body and "onclick" not in body and "tracker.example" not in body
    assert "javascript:" not in body
    dl = client.get(f"/api/conversations/{cid}/html/r1?download=1")
    assert 'filename="Regional-report.html"' in dl.headers["content-disposition"]

    # listed, titled from the first question, and reloadable with its turns
    listed = client.get("/api/conversations").json()
    assert listed[0]["id"] == cid and listed[0]["title"] == "Why did revenue drop in Q3?" and listed[0]["turns"] == 1
    again = client.get(f"/api/conversations/{cid}").json()
    assert len(again["turns"]) == 1 and again["turns"][0]["question"] == "Why did revenue drop in Q3?"

    # a fresh manager (= server restart) still has it
    server._manager = ConversationManager(tmp_path / "home")
    assert client.get(f"/api/conversations/{cid}").json()["turns"][0]["id"] == again["turns"][0]["id"]
    assert client.get(f"/api/conversations/{cid}/report.html").status_code == 200

    # delete
    assert client.delete(f"/api/conversations/{cid}").json() == {"ok": True}
    assert client.get(f"/api/conversations/{cid}").status_code == 404
    assert client.get("/api/conversations").json() == []


def test_errors(client):
    assert client.post("/api/conversations", json={"demo": "nope"}).status_code == 404
    assert client.post("/api/conversations/missing/ask", json={"question": "hi"}).status_code == 404
    assert client.delete("/api/conversations/missing").status_code == 404
    bad = client.post("/api/conversations/upload", files=[("files", ("notes.pdf", b"%PDF", "application/pdf"))])
    assert bad.status_code == 400


def test_upload_formats_and_new_chat(client):
    csv = b"day,amount\n2025-01-01,10\n2025-01-02,15\n"
    jl = b'{"id": 1, "user": {"name": "A", "city": "Pune"}}\n{"id": 2, "user": {"name": "B", "city": "Delhi"}}\n'
    c = client.post("/api/conversations/upload", files=[
        ("files", ("my sales.csv", csv, "text/csv")), ("files", ("events.jsonl", jl, "application/json"))]).json()
    tables = {t["table"]: t for t in c["tables"]}
    assert tables["my_sales"]["rows"] == 2
    assert {col["name"] for col in tables["events"]["columns"]} == {"id", "user_name", "user_city"}
    fresh = client.post("/api/conversations", json={"copy_from": c["id"]}).json()
    assert fresh["id"] != c["id"] and fresh["name"] == c["name"] and fresh["turns"] == []
    # deleting the copy keeps the original's files
    client.delete(f"/api/conversations/{fresh['id']}")
    assert client.get(f"/api/conversations/{c['id']}").status_code == 200


def test_saved_datasets_outlive_their_chat(client):
    csv = b"day,amount\n2025-01-01,10\n2025-01-02,15\n"
    c = client.post("/api/conversations/upload", files=[("files", ("sales.csv", csv, "text/csv"))]).json()
    assert c["can_save"] and c["saved_dataset"] is None

    d = client.post("/api/datasets", json={"conversation_id": c["id"], "name": "Daily sales"}).json()
    assert d["name"] == "Daily sales" and d["tables"] == 1 and d["rows"] == 2 and d["files"] == ["sales.csv"]
    assert client.get(f"/api/conversations/{c['id']}").json()["saved_dataset"] == d["id"]
    # saving again returns the same dataset instead of a duplicate
    assert client.post("/api/datasets", json={"conversation_id": c["id"]}).json()["id"] == d["id"]

    # the dataset survives deleting the chat it came from, and starts new chats
    client.delete(f"/api/conversations/{c['id']}")
    assert [x["id"] for x in client.get("/api/datasets").json()] == [d["id"]]
    new = client.post("/api/conversations", json={"dataset": d["id"]}).json()
    assert new["name"] == "Daily sales" and new["tables"][0]["rows"] == 2 and new["saved_dataset"] == d["id"]

    client.patch(f"/api/datasets/{d['id']}", json={"name": "Sales by day"})
    assert client.get("/api/datasets").json()[0]["name"] == "Sales by day"
    # deleting the dataset keeps chats made from it (they have their own copy)
    assert client.delete(f"/api/datasets/{d['id']}").status_code == 200
    assert client.get(f"/api/conversations/{new['id']}").status_code == 200
    assert client.get("/api/datasets").json() == []


def test_upload_can_save_directly_and_demos_cannot_be_saved(client):
    csv = b"a,b\n1,2\n"
    c = client.post("/api/conversations/upload", data={"save": "true"},
                    files=[("files", ("t.csv", csv, "text/csv"))]).json()
    assert c["saved_dataset"] is not None
    demo = client.post("/api/conversations", json={"demo": "parts_sales"}).json()
    assert not demo["can_save"]
    assert client.post("/api/datasets", json={"conversation_id": demo["id"]}).status_code == 400

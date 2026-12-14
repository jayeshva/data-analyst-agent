"""Agent loop tests against a scripted fake Claude client (no network, no cost)."""

from types import SimpleNamespace as NS

from analyst.agent import AnalystAgent
from analyst.config import Settings
from analyst.datastore import DataStore
from analyst.evaluation import score


def text(t):
    return NS(type="text", text=t)


def tool(i, name, **inp):
    return NS(type="tool_use", id=f"tu_{i}", name=name, input=inp)


def resp(*blocks, stop="tool_use"):
    usage = NS(input_tokens=1000, output_tokens=200, cache_read_input_tokens=5000, cache_creation_input_tokens=0)
    return NS(content=list(blocks), stop_reason=stop, usage=usage, stop_details=None)


class FakeClient:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kw):
        # snapshot what the agent sent, so tests can check the conversation
        self.calls.append({**kw, "messages": [dict(m) for m in kw["messages"]]})
        return self.script.pop(0)


REPORT = dict(
    answerable=True,
    headline="Revenue fell from $1,500 in Q2 to $750 in Q3, and the Midwest accounts for most of the drop.",
    drivers=[{"finding": "Midwest revenue fell from $1,000 to $300.", "evidence": ["q2"]}],
    caveats=["Q2 = Apr-Jun 2025, Q3 = Jul-Sep 2025."],
    next_questions=["Which parts drove the Midwest decline?"],
    chart_ids=["c1"],
)

Q_SQL = ("SELECT region, SUM(revenue) FILTER (WHERE order_date < '2025-07-01') AS q2, "
         "SUM(revenue) FILTER (WHERE order_date >= '2025-07-01') AS q3 FROM sales GROUP BY 1 ORDER BY 1")


def test_full_loop_with_self_correction(sales_csv):
    store = DataStore.from_csvs([sales_csv])
    client = FakeClient([
        resp(text("Plan: compare quarters, then split by region."),
             tool(1, "run_sql", purpose="Totals", sql="SELECT SUM(revenu) FROM sales")),  # typo -> error
        resp(tool(2, "run_sql", purpose="Totals", sql="SELECT SUM(revenue) FILTER (WHERE order_date < '2025-07-01') AS q2, "
                                                      "SUM(revenue) FILTER (WHERE order_date >= '2025-07-01') AS q3 FROM sales")),
        resp(tool(3, "run_sql", purpose="By region", sql=Q_SQL),
             tool(4, "create_chart", result_id="q2", chart_type="bar", x="region", y=["q2", "q3"],
                  color=None, title="Midwest drove the drop", y_label="Revenue")),
        resp(tool(5, "submit_report", **REPORT)),
    ])
    agent = AnalystAgent(store, Settings(max_tool_calls=10), client=client)
    res = agent.run("Why did revenue drop in Q3?")

    assert res.stop == "completed" and res.report["headline"].startswith("Revenue fell")
    assert res.tool_calls == 4  # submit_report is not counted
    assert res.grounding.ok, [n.text for n in res.grounding.ungrounded]
    assert "c1" in agent.toolbox.charts
    # the SQL error went back to the model as an error result
    second_call_last_msg = client.calls[1]["messages"][-1]["content"][0]
    assert second_call_last_msg["is_error"] and "revenu" in second_call_last_msg["content"]
    # guardrail-relevant request settings
    kw = client.calls[0]
    assert kw["thinking"]["type"] == "adaptive" and kw["fallbacks"] == "default"
    assert all(t.get("strict") for t in kw["tools"])
    assert res.cost > 0 and res.currency == "USD" and res.provider == "anthropic"


def test_follow_up_keeps_context(sales_csv):
    store = DataStore.from_csvs([sales_csv])
    client = FakeClient([
        resp(tool(1, "submit_report", **{**REPORT, "chart_ids": []})),
        resp(text("Mostly a supply issue: one Midwest order was cancelled."), stop="end_turn"),
    ])
    agent = AnalystAgent(store, client=client)
    agent.run("Why did revenue drop?")
    res = agent.run("Supply or demand?")
    assert res.stop == "text_only"
    last_user = client.calls[1]["messages"][-1]
    # follow-up text is appended to the same user turn that carries the tool result
    assert last_user["role"] == "user"
    assert [b["type"] for b in last_user["content"]] == ["tool_result", "text"]


def test_step_limit_forces_report(sales_csv):
    store = DataStore.from_csvs([sales_csv])
    q = "SELECT COUNT(*) AS n FROM sales"
    client = FakeClient([
        resp(tool(1, "run_sql", purpose="a", sql=q)),
        resp(tool(2, "run_sql", purpose="b", sql=q)),
        resp(tool(3, "run_sql", purpose="c", sql=q)),  # over the limit -> rejected
        resp(tool(4, "submit_report", **{**REPORT, "headline": "There are 5 orders.", "drivers": [], "chart_ids": []})),
    ])
    agent = AnalystAgent(store, Settings(max_tool_calls=2), client=client)
    res = agent.run("How many orders?")
    assert res.tool_calls == 2 and res.report is not None
    rejected = client.calls[3]["messages"][-1]["content"][0]
    assert rejected["is_error"] and "Step budget" in rejected["content"]


def test_unanswerable_and_ungrounded_scoring(sales_csv):
    store = DataStore.from_csvs([sales_csv])
    client = FakeClient([
        resp(tool(1, "submit_report", answerable=False, headline="The data has no cost column, so margin can't be computed.",
                  drivers=[], caveats=[], next_questions=[], chart_ids=[])),
    ])
    res = AnalystAgent(store, client=client).run("What was the profit margin?")
    assert score({"type": "unanswerable", "expected": "", "tolerance": ""}, res).correct_answer

    bad = dict(answerable=True, headline="Total revenue was $2,250, up 37% on last year.",
               drivers=[], caveats=[], next_questions=[], chart_ids=[])
    client = FakeClient([
        resp(tool(1, "run_sql", purpose="t", sql="SELECT SUM(revenue) AS rev FROM sales")),
        resp(tool(2, "submit_report", **bad)),  # sent back once: 37% matches no result
        resp(tool(3, "submit_report", **bad)),  # resubmitted unchanged: accepted, still flagged
    ])
    res = AnalystAgent(store, client=client).run("Total revenue?")
    sent_back = client.calls[2]["messages"][-1]["content"][0]
    assert sent_back["is_error"] and "37%" in sent_back["content"]
    sc = score({"type": "number", "expected": "2250", "tolerance": "0.01"}, res)
    assert sc.correct_answer and not sc.correct_reasoning  # 37% was never queried
    assert [n.text for n in res.grounding.ungrounded] == ["37%"]


def test_stop_ends_cleanly_and_the_chat_can_continue(sales_csv):
    store = DataStore.from_csvs([sales_csv])
    client = FakeClient([
        resp(tool(1, "run_sql", purpose="a", sql="SELECT COUNT(*) AS n FROM sales")),
        resp(text("Picking up where we stopped."), stop="end_turn"),
    ])
    agent = AnalystAgent(store, client=client)
    create = client._create

    def press_stop_during_the_call(**kw):  # the user presses Stop while the model is answering
        agent.stop()
        return create(**kw)

    client.beta.messages.create = press_stop_during_the_call
    res = agent.run("How many orders?")
    assert res.stop == "stopped" and res.tool_calls == 0
    # the pending tool call was answered, so the history is valid for the next question
    last = agent.llm.messages[-1]["content"][0]
    assert last["type"] == "tool_result" and "Stop" in last["content"]

    client.beta.messages.create = create
    follow = agent.run("Continue")
    assert follow.stop == "text_only" and follow.final_text.startswith("Picking up")

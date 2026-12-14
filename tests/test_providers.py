"""Gemini and Sarvam adapters driven through the real agent loop with fake SDK clients (no network)."""

import json
from types import SimpleNamespace as NS

from google.genai import types

from analyst.agent import AnalystAgent
from analyst.datastore import DataStore
from analyst.llm import make_provider
from analyst.tools import validate, TOOLS

SQL = "SELECT region, SUM(revenue) AS revenue FROM sales GROUP BY 1 ORDER BY revenue DESC"
REPORT = {"answerable": True, "headline": "Midwest leads with $1,300 of revenue.",
          "drivers": [{"finding": "Midwest $1,300 vs West $950.", "evidence": ["q1"]}],
          "caveats": [], "next_questions": [], "chart_ids": []}


# ---------------------------------------------------------------- Gemini
def g_resp(*parts, finish="STOP"):
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=list(parts)), finish_reason=finish)],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=1200, candidates_token_count=150, thoughts_token_count=50, cached_content_token_count=200),
    )


def g_call(cid, name, **args):
    return types.Part(function_call=types.FunctionCall(id=cid, name=name, args=args), thought_signature=b"sig-" + cid.encode())


class FakeGemini:
    def __init__(self, script):
        self.script, self.calls = list(script), []
        self.models = NS(generate_content=self._gen)

    def _gen(self, model, contents, config):
        self.calls.append({"model": model, "contents": list(contents), "config": config})
        return self.script.pop(0)


def test_gemini_loop_preserves_signatures_and_echoes_ids(sales_csv):
    store = DataStore.from_csvs([sales_csv])
    fake = FakeGemini([
        g_resp(types.Part(text="Plan: total revenue by region.", thought=True),
               g_call("c1", "run_sql", purpose="Revenue by region", sql=SQL)),
        g_resp(g_call("c2", "submit_report", **REPORT)),
    ])
    agent = AnalystAgent(store, provider=make_provider("gemini", client=fake))
    res = agent.run("Which region has the most revenue?")

    assert res.stop == "completed" and res.report["headline"].startswith("Midwest")
    assert res.grounding.ok and res.currency == "USD" and res.provider == "gemini"
    assert res.usage == {"input_tokens": 2000, "output_tokens": 400, "cache_read_input_tokens": 400,
                         "cache_creation_input_tokens": 0}
    assert [e.data["text"] for e in res.events if e.kind == "thinking"] == ["Plan: total revenue by region."]

    cfg = fake.calls[0]["config"]
    assert cfg.automatic_function_calling.disable and cfg.thinking_config.include_thoughts
    assert {d.name for d in cfg.tools[0].function_declarations} == {t.name for t in TOOLS}
    second = fake.calls[1]["contents"]
    # model turn sent back untouched (thought signature intact), then the function response with the same id
    assert second[1].role == "model" and second[1].parts[1].thought_signature == b"sig-c1"
    fr = second[2].parts[0].function_response
    assert second[2].role == "user" and fr.id == "c1" and fr.name == "run_sql" and "q1" in fr.response["result"]


def test_gemini_safety_stop_is_a_refusal(sales_csv):
    store = DataStore.from_csvs([sales_csv])
    fake = FakeGemini([g_resp(types.Part(text=""), finish="SAFETY")])
    res = AnalystAgent(store, provider=make_provider("gemini", client=fake)).run("hi")
    assert res.stop == "refusal"


# ---------------------------------------------------------------- Sarvam
def s_resp(content=None, calls=(), finish="stop", reasoning=None):
    tool_calls = [NS(id=cid, type="function", function=NS(name=name, arguments=args)) for cid, name, args in calls]
    msg = NS(content=content, tool_calls=tool_calls or None, reasoning_content=reasoning, refusal=None)
    usage = NS(prompt_tokens=1000, completion_tokens=300, prompt_tokens_details=NS(cached_tokens=100))
    return NS(choices=[NS(message=msg, finish_reason=finish)], usage=usage)


class FakeSarvam:
    def __init__(self, script):
        self.script, self.calls = list(script), []
        self.chat = NS(completions=self._create)

    def _create(self, **kw):
        self.calls.append({**kw, "messages": [dict(m) for m in kw["messages"]]})
        return self.script.pop(0)


def test_sarvam_loop_handles_bad_json_and_validation(sales_csv):
    store = DataStore.from_csvs([sales_csv])
    fake = FakeSarvam([
        s_resp(reasoning="I should query revenue by region.",
               calls=[("t1", "run_sql", '{"purpose": "x", "sql": '),            # truncated JSON
                      ("t2", "run_sql", json.dumps({"sql": SQL}))],              # missing "purpose"
               finish="tool_calls"),
        s_resp(calls=[("t3", "run_sql", json.dumps({"purpose": "Revenue by region", "sql": SQL}))], finish="tool_calls"),
        s_resp(calls=[("t4", "submit_report", json.dumps(REPORT))], finish="tool_calls"),
    ])
    agent = AnalystAgent(store, provider=make_provider("sarvam", client=fake))
    res = agent.run("Which region has the most revenue?")

    assert res.stop == "completed" and res.grounding.ok
    assert res.currency == "INR" and res.cost > 0
    assert res.tool_calls == 2  # t2 (invalid args, reported back) and t3; t1 never ran
    first = fake.calls[0]
    assert first["messages"][0]["role"] == "system" and first["tool_choice"] == "auto"
    assert first["tools"][0]["type"] == "function" and first["tools"][0]["function"]["name"] == "run_sql"
    msgs = fake.calls[1]["messages"]
    assert msgs[2]["role"] == "assistant" and [c["id"] for c in msgs[2]["tool_calls"]] == ["t1", "t2"]
    assert msgs[3] == {"role": "tool", "tool_call_id": "t1", "content": msgs[3]["content"]}
    assert msgs[3]["content"].startswith("INVALID_JSON")
    assert "missing purpose" in msgs[4]["content"] and msgs[4]["content"].startswith("ERROR:")


def test_validate_schema_subset():
    chart = next(t for t in TOOLS if t.name == "create_chart").schema
    ok = {"result_id": "q1", "chart_type": "bar", "x": "a", "y": ["b"], "color": None, "title": "t", "y_label": None}
    assert validate(chart, ok) is None
    assert "chart_type" in validate(chart, {**ok, "chart_type": "radar"})
    assert "y[0]" in validate(chart, {**ok, "y": [1]})
    assert "unexpected" in validate(chart, {**ok, "extra": 1})


def test_gemini_follow_up_after_report_starts_a_clean_user_turn(sales_csv):
    store = DataStore.from_csvs([sales_csv])
    fake = FakeGemini([
        g_resp(g_call("c1", "submit_report", **{**REPORT, "headline": "Midwest leads.", "drivers": []})),
        g_resp(types.Part(text="Mostly supply.")),
    ])
    agent = AnalystAgent(store, provider=make_provider("gemini", client=fake))
    agent.run("Which region has the most revenue?")
    res = agent.run("Supply or demand?")
    assert res.stop == "text_only"
    sent = fake.calls[1]["contents"]
    # ... user[function_response] -> model["Done."] -> user["Supply or demand?"]: never text mixed into a
    # function-response turn (Vertex AI rejects that as "ending with a model turn")
    assert [c.role for c in sent[-3:]] == ["user", "model", "user"]
    assert all(p.function_response is not None for p in sent[-3].parts)
    assert sent[-1].parts[0].text.startswith("Supply or demand?")


def test_vertex_uses_the_key_when_no_cloud_login_exists(monkeypatch, tmp_path):
    from analyst.llm.gemini import client_kwargs

    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "my-project")
    monkeypatch.setenv("VERTEX_API_KEY", "vk-test")
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(tmp_path))  # no gcloud login here
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(tmp_path / "missing.json"))
    monkeypatch.delenv("ANALYST_VERTEX_AUTH", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    assert client_kwargs() == {"vertexai": True, "api_key": "vk-test"}  # e.g. on Render

    (tmp_path / "application_default_credentials.json").write_text("{}")
    assert client_kwargs()["project"] == "my-project"  # a gcloud login exists: use it

    (tmp_path / "application_default_credentials.json").unlink()
    monkeypatch.delenv("VERTEX_API_KEY")
    assert client_kwargs()["project"] == "my-project"  # no key either: ADC, with its own error

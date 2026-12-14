"""Per-question budgets and the trailing-zero rule of the number check."""

from analyst.budget import cap_effort, classify, plan
from analyst.grounding import check_grounding

import pandas as pd


def test_questions_get_budgets_by_kind():
    assert classify("hi!") == "chat"
    assert classify("How many orders are there?") == "lookup"
    assert classify("Why did revenue drop in Q3?") == "analysis"
    assert classify("Analyse this dataset and give me an HTML report") == "deep"
    assert classify("make it dark", has_reports=True) == "edit"
    assert classify("make it dark") != "edit"  # no report to change yet
    assert classify("continue", previous="deep") == "deep"
    assert classify("continue") == "analysis"


def test_budget_respects_ceilings():
    b = plan("Give me a full overview of the data", max_steps=10, effort_ceiling="medium")
    assert b.kind == "deep" and b.steps == 10 and b.effort == "medium"
    assert plan("thanks", 30, "high").effort == "low"
    # snapped to a level the provider accepts
    assert cap_effort("high", "max", ["low", "medium", "high"]) == "high"
    assert cap_effort("high", "xhigh", ["low", "high"]) == "high"
    assert cap_effort("medium", "high", ["low", "high"]) == "low"


def test_padded_zeros_are_formatting_not_precision():
    df = pd.DataFrame({"refund": [240144.58, 34811.66]})
    g = check_grounding("Refunds were $240,145.00 and $34,811.70.", [df], [])
    assert g.ok, [n.text for n in g.ungrounded]
    # a real mismatch is still caught
    assert not check_grounding("Refunds were $240,150.00.", [df], []).ok

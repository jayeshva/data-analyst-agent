import pandas as pd

from analyst.grounding import check_grounding, extract_numbers

FRAME = pd.DataFrame({"region": ["Midwest", "West"], "q3_minus_q2": [-1234567.8, -98765.4],
                      "share": [0.6794, 0.1206], "pct_change": [-12.5037, -3.2]})


def test_extracts_units_and_skips_years():
    nums = {n.text: n for n in extract_numbers("In Q3 2025 revenue fell $1.2M (12.5%) across 48,000 orders in 5 regions.")}
    assert "$1.2M" in nums and nums["$1.2M"].value == 1.2e6 and nums["$1.2M"].tolerance == 0.05e6
    assert "12.5%" in nums and nums["12.5%"].is_percent
    assert "48,000" in nums
    assert not any(t.startswith("2025") for t in nums)  # year skipped
    assert not any(t == "5" for t in nums)              # small count skipped


def test_grounded_numbers_pass_at_display_precision():
    text = "Revenue fell 12.5% ($1.23M). The Midwest drove 68% of the drop; the West fell by $98.8K."
    rep = check_grounding(text, [FRAME], [])
    assert rep.ok, [n.text for n in rep.ungrounded]


def test_made_up_numbers_are_flagged():
    text = "Revenue fell 15% and the Midwest lost $2.4M."
    rep = check_grounding(text, [FRAME], [])
    assert {n.text for n in rep.ungrounded} == {"15%", "$2.4M"}


def test_numbers_from_python_output_and_question_count():
    rep = check_grounding("Correlation is 0.83 over 21 months.", [], ["r = 0.8312", "months: 21"])
    assert rep.ok

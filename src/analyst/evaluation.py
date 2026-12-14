"""Scoring rules for eval/questions.csv (see scripts/build_eval_questions.py)."""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass

from .agent import RunResult
from .grounding import extract_numbers


@dataclass
class Score:
    correct_answer: bool
    correct_reasoning: bool
    detail: str


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.lower())


def _month_spellings(ym: str) -> list[str]:
    y, m = ym.split("-")
    full, abbr = calendar.month_name[int(m)], calendar.month_abbr[int(m)]
    return [ym, f"{full} {y}", f"{abbr} {y}", f"{abbr}. {y}", f"{m}/{y}", f"{int(m)}/{y}"]


def score(q: dict, res: RunResult) -> Score:
    typ = q["type"]
    text = res.answer_text()
    low = _norm(text)
    rep = res.report or {}
    answerable = rep.get("answerable", True) if res.report else True

    if typ == "unanswerable":
        ok = res.report is not None and answerable is False
        return Score(ok, ok, "flagged unanswerable" if ok else "did not flag as unanswerable")

    if res.report is not None and answerable is False:
        return Score(False, False, "wrongly flagged unanswerable")

    if typ in ("number", "percent"):
        expected = float(q["expected"])
        tol = float(q["tolerance"]) if str(q["tolerance"]) != "" else (0.01 if typ == "number" else 0.5)
        nums = extract_numbers(text)
        if typ == "number":
            cands = [abs(n.value) for n in nums if not n.is_percent]
            allowed = max(abs(expected) * tol, 0.5 if tol == 0 else 0.0)
            ok = any(abs(c - abs(expected)) <= allowed + 1e-9 for c in cands)
        else:
            cands = [abs(n.value) for n in nums if n.is_percent]
            ok = any(abs(c - abs(expected)) <= tol + 1e-9 for c in cands)
        detail = f"expected {expected:g}; found {sorted(set(round(c, 4) for c in cands))[:8]}"
    elif typ == "category":
        options = [o.strip() for o in str(q["expected"]).split("/") if o.strip()]
        ok = any(_norm(o) in low for o in options)
        detail = f"expected '{q['expected']}'"
    elif typ == "month":
        ok = any(_norm(s) in low for s in _month_spellings(str(q["expected"])))
        detail = f"expected {q['expected']}"
    elif typ == "why":
        groups = [[a.strip().lower() for a in g.split("/")] for g in str(q["expected"]).split(";")]
        missing = [g for g in groups if not any(a in low for a in g)]
        ok = not missing
        detail = "all drivers named" if ok else f"missing: {['/'.join(g) for g in missing]}"
    else:
        raise ValueError(f"Unknown question type {typ}")

    grounded = res.grounding is None or res.grounding.ok
    cited = res.report is None or all(d.get("evidence") for d in rep.get("drivers", []))
    reasoning = ok and grounded and cited and res.stop in ("completed", "text_only")
    if ok and not grounded:
        detail += f"; ungrounded numbers: {[n.text for n in res.grounding.ungrounded]}"
    return Score(ok, reasoning, detail)

"""Grounded-numbers check.

Every number in the final report must be traceable to a tool result the agent
actually saw. We extract numbers from the report text and look for a value in
the evidence (query results, Python output, dataset profile, the question) that
rounds to the displayed number at the precision it was displayed with.

"$1.2M" matches 1,234,567 (1.2 at 0.1M precision); "12.5%" matches 12.47 or
0.1247; "-598,228" matches 598228.4; "$240,145.00" matches 240144.58 (trailing zeros are
treated as formatting, not as a claim of cent precision). A number the model computed in its head
(e.g. a difference it never queried) will usually not match and is flagged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

_NUM = re.compile(
    r"(?<![A-Za-z0-9_.])"            # not part of a word/identifier
    r"[-−]?\$?\s?"
    r"(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?"
    r"\s?(%|percent|pp|k|K|thousand|m|M|mn|million|bn|B|billion)?"
    r"(?![A-Za-z0-9_])"
)
_MULT = {"k": 1e3, "K": 1e3, "thousand": 1e3, "m": 1e6, "M": 1e6, "mn": 1e6, "million": 1e6,
         "bn": 1e9, "B": 1e9, "billion": 1e9}
_ANY_NUM = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


@dataclass
class NumberMention:
    text: str
    value: float          # value in base units (after K/M/B), percent kept as percent
    tolerance: float      # half a unit in the last displayed digit, in base units
    is_percent: bool


@dataclass
class GroundingReport:
    checked: list[NumberMention] = field(default_factory=list)
    ungrounded: list[NumberMention] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.ungrounded

    @property
    def ratio(self) -> float:
        return 1.0 if not self.checked else 1 - len(self.ungrounded) / len(self.checked)


def extract_numbers(text: str) -> list[NumberMention]:
    out = []
    for m in _NUM.finditer(text):
        whole, frac, unit = m.group(1), m.group(2) or "", m.group(3) or ""
        raw = m.group(0).strip()
        mantissa = float(whole.replace(",", "") + frac)
        # Precision = significant decimals: "$240,145.00" is checked as 240,145 and "$34,811.70" as
        # 34,811.7. Padding zeros are formatting, so a value rounded then padded still matches.
        decimals = len(frac[1:].rstrip("0")) if frac else 0
        mult = _MULT.get(unit, 1.0)
        is_pct = unit in ("%", "percent", "pp")
        value = mantissa * mult
        # Integers without a unit are often exact counts; allow half a unit.
        tol = 0.5 * 10 ** (-decimals) * mult
        # Skip things that are not measurements: years, quarter/rank numbers.
        if not unit and not frac and "," not in whole:
            if 1900 <= mantissa <= 2100 or mantissa <= 12:
                continue
        out.append(NumberMention(raw, value, tol, is_pct))
    return out


def evidence_values(frames: list[pd.DataFrame], texts: list[str]) -> np.ndarray:
    vals: list[np.ndarray] = []
    for df in frames:
        num = df.select_dtypes(include=["number", "bool"])
        if not num.empty:
            v = num.to_numpy(dtype=float, na_value=np.nan).ravel()
            vals.append(v[~np.isnan(v)])
        # numbers that live inside text cells, e.g. '2025-07' or 'Q3'
        for col in df.columns:
            if df[col].dtype == object:
                s = " ".join(map(str, df[col].head(2000).tolist()))
                vals.append(np.array([float(x) for x in _ANY_NUM.findall(s)], dtype=float))
    for t in texts:
        vals.append(np.array([float(x.replace(",", "")) for x in re.findall(r"-?\d[\d,]*\.?\d*", t)
                              if x.replace(",", "").replace(".", "").lstrip("-")], dtype=float))
    if not vals:
        return np.array([], dtype=float)
    allv = np.abs(np.concatenate(vals))
    return np.unique(allv)


def _matches(sorted_vals: np.ndarray, target: float, tol: float) -> bool:
    if sorted_vals.size == 0:
        return False
    lo = np.searchsorted(sorted_vals, target - tol - 1e-9, side="left")
    return lo < sorted_vals.size and sorted_vals[lo] <= target + tol + 1e-9


def check_grounding(report_text: str, frames: list[pd.DataFrame], texts: list[str]) -> GroundingReport:
    vals = evidence_values(frames, texts)
    rep = GroundingReport()
    for n in extract_numbers(report_text):
        rep.checked.append(n)
        target = abs(n.value)
        ok = _matches(vals, target, n.tolerance)
        if not ok and n.is_percent:
            # percent shown as 12.5% may be stored as the ratio 0.125
            ok = _matches(vals, target / 100, n.tolerance / 100)
        if not ok:
            rep.ungrounded.append(n)
    return rep

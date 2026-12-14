"""Per-question budget: how many tool calls and how much reasoning a question gets.

A greeting should not get the same 25 steps and high reasoning as "analyse this dataset and
build an HTML report". The question is sorted into a kind by simple wording cues (free, instant,
no extra model call); each kind has a step budget and a reasoning effort. The configured values
(ANALYST_MAX_TOOL_CALLS, the provider's effort setting) are ceilings, never exceeded.

If the model is still making progress when its budget runs out, it gets one extension (half
the budget again, up to the ceiling) before it is asked to wrap up.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

EFFORT_ORDER = ["none", "minimal", "low", "medium", "high", "xhigh", "max"]

# Effort levels each provider accepts (Claude: output_config.effort; Gemini: thinking_level;
# Sarvam: reasoning_effort).
PROVIDER_EFFORTS = {
    "claude": ["low", "medium", "high", "xhigh", "max"],
    "gemini": ["low", "medium", "high"],
    "sarvam": ["low", "medium", "high"],
}


@dataclass(frozen=True)
class Budget:
    kind: str      # chat | edit | lookup | analysis | deep
    steps: int     # tool calls for this question (before any extension)
    effort: str    # low | medium | high (capped by the provider's configured effort)
    label: str     # shown in the UI

    def to_dict(self) -> dict:
        # "kind" is taken by the event itself, so the question kind travels as "type"
        return {"type": self.kind, "steps": self.steps, "effort": self.effort, "label": self.label}


KINDS = {
    "chat": (2, "low", "Quick reply"),
    "edit": (6, "medium", "Report change"),
    "lookup": (8, "medium", "Quick lookup"),
    "analysis": (16, "high", "Analysis"),
    "deep": (26, "high", "Deep analysis"),
}

_DEEP = re.compile(
    r"\b(html|report|dashboard|overview|analy[sz]e (this|the|my)|analysis of|deep ?dive|comprehensive|"
    r"full (analysis|picture|review)|everything|explore|eda|summari[sz]e (the|this) (data|dataset)|"
    r"what('s| is) interesting|insights?)\b", re.I)
_WHY = re.compile(
    r"\b(why|cause|caused|driver|drivers|drove|explain|root cause|impact|compare|comparison|versus|vs\.?|"
    r"trend|trends|changed?|growth|decline|drop|dropped|increase|forecast|segment|correlat\w*|"
    r"breakdown|break down|which .* most|anomal\w*|outliers?)\b", re.I)
_EDIT = re.compile(
    r"\b(make it|change (the )?(colou?rs?|theme|font|style|title|layout)|restyle|dark(er)? (mode|theme)?|"
    r"light(er)? (mode|theme)|brand colou?rs?|shorter|longer|translate|in (spanish|french|german|hindi|tamil)|"
    r"rename|reword|remove the|add a (section|table|chart) to the report|bigger|smaller|font)\b", re.I)
_LOOKUP = re.compile(
    r"^\s*(how many|how much|what('s| is| was| are| were) (the )?(total|number|count|average|mean|max|min|"
    r"sum|median|top|largest|smallest|highest|lowest)|list|show( me)?|top \d+|give me the|count)\b", re.I)
_CONTINUE = re.compile(
    r"^\s*(continue|go on|keep going|carry on|proceed|resume|finish( it| the (report|analysis))?|"
    r"go ahead|yes,? (continue|go ahead|please)|do it|next)\b[\s!.?]*$", re.I)
_CHAT = re.compile(
    r"^\s*(hi|hello|hey|thanks|thank you|thx|ok(ay)?|cool|great|nice|bye|good (morning|evening|night)|"
    r"who are you|what can you do|help)\b[\s!.?]*$", re.I)


def classify(question: str, has_reports: bool = False, previous: str | None = None) -> str:
    q = " ".join(question.split())
    if _CONTINUE.match(q):
        # "continue" picks up the previous question's work, at least at analysis size
        return previous if previous in ("analysis", "deep") else "analysis"
    if _CHAT.match(q):
        return "chat"
    if has_reports and _EDIT.search(q) and not _WHY.search(q):
        return "edit"
    if _DEEP.search(q):
        return "deep"
    if _WHY.search(q) or len(q) > 160:
        return "analysis"
    if _LOOKUP.match(q):
        return "lookup"
    return "analysis" if len(q.split()) > 8 else "lookup"


def cap_effort(wanted: str, ceiling: str, allowed: list[str] | None = None) -> str:
    """The wanted effort, not above the configured ceiling, snapped to a level the provider accepts."""
    rank = {e: i for i, e in enumerate(EFFORT_ORDER)}
    level = wanted if rank.get(wanted, 4) <= rank.get(ceiling, 4) else ceiling
    if allowed and level not in allowed:
        # nearest accepted level at or below; else the lowest accepted
        below = [e for e in allowed if rank.get(e, 0) <= rank.get(level, 0)]
        level = max(below, key=lambda e: rank.get(e, 0)) if below else min(allowed, key=lambda e: rank.get(e, 0))
    return level


def plan(question: str, max_steps: int, effort_ceiling: str, has_reports: bool = False,
         allowed_efforts: list[str] | None = None, previous: str | None = None) -> Budget:
    kind = classify(question, has_reports, previous)
    steps, effort, label = KINDS[kind]
    return Budget(kind, min(steps, max_steps), cap_effort(effort, effort_ceiling, allowed_efforts), label)

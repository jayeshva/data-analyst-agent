"""JSON-safe payloads for agent events: what the UI streams, and what a saved conversation stores."""

from __future__ import annotations

import json
from typing import Any

import pandas as pd

from .charts import ChartSpec
from .datastore import DataStore, QueryResult
from .grounding import GroundingReport
from .sandbox import PythonResult


def frame_payload(df: pd.DataFrame, limit: int = 200) -> dict:
    """{columns, rows} with JSON-safe values (NaN -> null, dates -> ISO strings)."""
    data = json.loads(df.head(limit).to_json(orient="split", index=False, date_format="iso", default_handler=str))
    return {"columns": [str(c) for c in data["columns"]], "rows": data["data"]}


def chart_payload(spec: ChartSpec, store: DataStore) -> dict:
    res = store.results.get(spec.result_id)
    data = json.loads(res.df.to_json(orient="records", date_format="iso", default_handler=str)) if res else []
    return {
        "id": spec.id, "result_id": spec.result_id, "chart_type": spec.chart_type, "x": spec.x, "y": spec.y,
        "color": spec.color, "title": spec.title, "y_label": spec.y_label, "data": data,
    }


def artifact_payload(art: Any, store: DataStore) -> dict:
    if isinstance(art, QueryResult):
        return {"result": {"id": art.id, "sql": art.sql, "total_rows": len(art.df), "truncated": art.truncated,
                           "elapsed_ms": round(art.elapsed_s * 1000), **frame_payload(art.df)}}
    if isinstance(art, PythonResult):
        return {"python": {"ok": art.ok, "stdout": art.stdout, "error": art.error,
                           "elapsed_ms": round(art.elapsed_s * 1000)}}
    if isinstance(art, ChartSpec):
        return {"chart": chart_payload(art, store)}
    from .tools import HtmlReport

    if isinstance(art, HtmlReport):
        return {"html_report": {"id": art.id, "title": art.title, "grounding": art.grounding,
                                "revises": art.revises, "created_at": art.created_at, "chars": len(art.html)}}
    return {}


def grounding_payload(g: GroundingReport) -> dict:
    return {"ok": g.ok, "checked": [n.text for n in g.checked], "ungrounded": [n.text for n in g.ungrounded]}


def spec_to_dict(spec: ChartSpec) -> dict:
    return {"id": spec.id, "result_id": spec.result_id, "chart_type": spec.chart_type, "x": spec.x,
            "y": list(spec.y), "color": spec.color, "title": spec.title, "y_label": spec.y_label}


def spec_from_dict(d: dict) -> ChartSpec:
    return ChartSpec(**d)

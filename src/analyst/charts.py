"""Chart specs created by the agent and rendered by the UI.

The agent never draws pixels or invents data: it names a query result and the
columns to plot. The figure is drawn by the web UI from that stored result, so every chart
is grounded in a query the user can inspect.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

CHART_TYPES = ("bar", "horizontal_bar", "line", "area", "scatter", "pie")


@dataclass
class ChartSpec:
    id: str
    result_id: str
    chart_type: str
    x: str
    y: list[str]
    color: str | None
    title: str
    y_label: str | None = None

    def validate(self, df: pd.DataFrame) -> None:
        if self.chart_type not in CHART_TYPES:
            raise ValueError(f"chart_type must be one of {', '.join(CHART_TYPES)}")
        missing = [c for c in [self.x, *self.y, self.color] if c and c not in df.columns]
        if missing:
            raise ValueError(f"Columns not in {self.result_id}: {missing}. Available: {list(df.columns)}")
        if len(df) > 500:
            raise ValueError(f"{self.result_id} has {len(df)} rows; aggregate to at most 500 points first.")


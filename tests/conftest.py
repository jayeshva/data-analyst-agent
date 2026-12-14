import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))


@pytest.fixture(scope="session")
def sales_csv(tmp_path_factory) -> Path:
    df = pd.DataFrame({
        "order_date": pd.to_datetime(["2025-04-03", "2025-05-10", "2025-07-02", "2025-08-15", "2025-08-20"]).date,
        "region": ["Midwest", "West", "Midwest", "West", "Midwest"],
        "revenue": [1000.0, 500.0, 300.0, 450.0, 0.0],
        "delivery_status": ["On Time", "On Time", "Late", "On Time", "Cancelled"],
    })
    p = tmp_path_factory.mktemp("data") / "sales.csv"
    df.to_csv(p, index=False)
    return p


@pytest.fixture(autouse=True)
def _no_password(monkeypatch):
    """A password in a local .env must not lock the API tests out; test_auth sets its own."""
    monkeypatch.delenv("ANALYST_PASSWORD", raising=False)

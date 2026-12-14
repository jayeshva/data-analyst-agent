"""Generate the three synthetic demo datasets.

Each dataset has a deliberately planted "story" so that the agent's answers
can be checked against a known truth (see data/README.md). Generation is
deterministic: the same seed always produces the same files.

    python scripts/generate_datasets.py            # writes into ./data
    python scripts/generate_datasets.py --out tmp/
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

# One fixed seed per dataset. The parts seed was chosen so that random noise
# around the planted story matches the demo script (Midwest ~70% of the drop).
SEEDS = {"parts_sales.csv": 7, "saas_subscriptions.csv": 43, "ecommerce_orders.csv": 44}


# --------------------------------------------------------------------------
# 1. parts_sales.csv - equipment manufacturer, aftermarket parts orders
# --------------------------------------------------------------------------
# Story: Q3 2025 revenue fell vs Q2 2025. Most of the drop is in the Midwest,
# concentrated in Hydraulics parts shipped from the Chicago DC. Order volume
# (demand) held up; the Chicago DC had a supply shortage, so a large share of
# Midwest hydraulics orders were cancelled (backordered then cancelled) or
# shipped late. => It is a SUPPLY problem, not a DEMAND problem.

REGIONS = {
    # region: (share of orders, warehouse)
    "Northeast": (0.22, "Newark DC"),
    "Southeast": (0.18, "Atlanta DC"),
    "Midwest": (0.27, "Chicago DC"),
    "Southwest": (0.15, "Dallas DC"),
    "West": (0.18, "Reno DC"),
}
CATEGORIES = {
    # category: (n_parts, price_low, price_high, share of order lines)
    "Hydraulics": (60, 180, 2400, 0.24),
    "Engine": (70, 40, 1800, 0.22),
    "Electrical": (55, 15, 650, 0.16),
    "Drivetrain": (45, 120, 3200, 0.14),
    "Filters": (50, 8, 120, 0.14),
    "Undercarriage": (40, 90, 2600, 0.10),
}
PART_NOUNS = {
    "Hydraulics": ["Pump", "Cylinder", "Valve", "Hose Assembly", "Seal Kit", "Motor"],
    "Engine": ["Turbocharger", "Injector", "Gasket Set", "Water Pump", "Piston Kit", "Starter"],
    "Electrical": ["Alternator", "Sensor", "Wiring Harness", "Relay", "Battery", "Control Module"],
    "Drivetrain": ["Final Drive", "Axle Shaft", "Transmission Kit", "Clutch Pack", "Gear Set"],
    "Filters": ["Oil Filter", "Air Filter", "Fuel Filter", "Hydraulic Filter", "Cab Filter"],
    "Undercarriage": ["Track Chain", "Idler", "Roller", "Sprocket", "Track Shoe"],
}
SEGMENTS = {"Dealer": 0.55, "Fleet": 0.30, "Direct": 0.15}


def _parts_catalog(rng: np.random.Generator) -> pd.DataFrame:
    rows = []
    pid = 1000
    for cat, (n, lo, hi, _) in CATEGORIES.items():
        nouns = PART_NOUNS[cat]
        for i in range(n):
            pid += 1
            price = float(np.exp(rng.uniform(np.log(lo), np.log(hi))))
            rows.append(
                {
                    "part_id": f"P{pid}",
                    "part_name": f"{nouns[i % len(nouns)]} {chr(65 + (i // len(nouns)) % 26)}{i % 7 + 1}",
                    "category": cat,
                    "base_price": round(price, 2),
                    # popularity weight within category (long tail)
                    "weight": float(rng.pareto(3.0) + 0.5),
                }
            )
    return pd.DataFrame(rows)  # 320 parts


def make_parts_sales(rng: np.random.Generator) -> pd.DataFrame:
    catalog = _parts_catalog(rng)
    months = pd.period_range("2024-01", "2025-09", freq="M")
    # mild seasonality: spring/summer construction season is busier
    season = {1: 0.85, 2: 0.88, 3: 1.0, 4: 1.06, 5: 1.09, 6: 1.10,
              7: 1.07, 8: 1.06, 9: 1.03, 10: 0.97, 11: 0.92, 12: 0.85}
    base_orders = 2200

    cat_names = list(CATEGORIES)
    cat_p = np.array([CATEGORIES[c][3] for c in cat_names])
    cat_p /= cat_p.sum()
    reg_names = list(REGIONS)
    reg_p = np.array([REGIONS[r][0] for r in reg_names])
    reg_p /= reg_p.sum()
    seg_names = list(SEGMENTS)
    seg_p = np.array(list(SEGMENTS.values()))

    parts_by_cat = {c: catalog[catalog.category == c].reset_index(drop=True) for c in cat_names}
    customers = {r: [f"C{100 + i + 1000 * k}" for i in range(180)] for k, r in enumerate(reg_names)}

    frames = []
    for m in months:
        growth = 1 + 0.004 * (m.ordinal - months[0].ordinal)  # slow organic growth
        n = int(rng.poisson(base_orders * season[m.month] * growth))
        start = m.start_time
        days = rng.integers(0, m.days_in_month, n)
        order_date = start + pd.to_timedelta(days, unit="D")
        region = rng.choice(reg_names, n, p=reg_p)
        category = rng.choice(cat_names, n, p=cat_p)
        segment = rng.choice(seg_names, n, p=seg_p)

        part_idx = np.empty(n, dtype=int)
        for c in cat_names:
            mask = category == c
            w = parts_by_cat[c]["weight"].to_numpy()
            part_idx[mask] = rng.choice(len(w), mask.sum(), p=w / w.sum())

        df = pd.DataFrame({"order_date": order_date, "region": region,
                           "category": category, "customer_segment": segment})
        df["part_id"] = [parts_by_cat[c].at[i, "part_id"] for c, i in zip(category, part_idx)]
        df["part_name"] = [parts_by_cat[c].at[i, "part_name"] for c, i in zip(category, part_idx)]
        base_price = np.array([parts_by_cat[c].at[i, "base_price"] for c, i in zip(category, part_idx)])

        # 3% list price increase from Jan 2025
        price_mult = 1.03 if m.year >= 2025 else 1.0
        df["unit_price"] = np.round(base_price * price_mult * rng.normal(1, 0.02, n), 2)
        qty_scale = np.where(df.customer_segment == "Fleet", 3.0, np.where(df.customer_segment == "Dealer", 2.2, 1.3))
        df["quantity"] = 1 + rng.poisson(qty_scale)
        df["discount_pct"] = np.where(df.customer_segment == "Dealer",
                                      rng.choice([0.0, 0.05, 0.10], n, p=[0.3, 0.5, 0.2]),
                                      rng.choice([0.0, 0.05], n, p=[0.8, 0.2]))
        df["customer_id"] = [customers[r][j] for r, j in zip(region, rng.integers(0, 180, n))]
        df["warehouse"] = [REGIONS[r][1] for r in region]

        # ---- delivery outcome --------------------------------------------
        p_late = np.full(n, 0.07)
        p_cancel = np.full(n, 0.015)
        shock = (m.year == 2025) & (m.month in (7, 8, 9))
        if shock:
            mw = df.region.to_numpy() == "Midwest"
            hyd = df.category.to_numpy() == "Hydraulics"
            # Chicago DC hydraulics shortage: heavy cancellations and lateness
            p_cancel = np.where(mw & hyd, 0.55, np.where(mw, 0.06, p_cancel))
            p_late = np.where(mw & hyd, 0.30, np.where(mw, 0.16, p_late))
        u = rng.random(n)
        status = np.where(u < p_cancel, "Cancelled", np.where(u < p_cancel + p_late, "Late", "On Time"))
        df["delivery_status"] = status
        df["days_late"] = np.where(status == "Late", rng.integers(2, 21, n), 0)
        if shock:
            mwh = (df.region == "Midwest") & (df.category == "Hydraulics") & (df.delivery_status == "Late")
            df.loc[mwh, "days_late"] = rng.integers(10, 45, mwh.sum())
        lead = rng.integers(2, 6, n)
        ship = df.order_date + pd.to_timedelta(lead + df.days_late, unit="D")
        df["ship_date"] = ship.where(status != "Cancelled")
        frames.append(df)

    out = pd.concat(frames, ignore_index=True).sort_values("order_date", kind="stable").reset_index(drop=True)
    out["revenue"] = np.where(out.delivery_status == "Cancelled", 0.0,
                              np.round(out.quantity * out.unit_price * (1 - out.discount_pct), 2))
    out.insert(0, "order_id", [f"SO-{100000 + i}" for i in range(len(out))])

    # realistic imperfections: a few missing segments and discounts
    miss = rng.random(len(out))
    out.loc[miss < 0.008, "customer_segment"] = None
    out.loc[(miss >= 0.008) & (miss < 0.012), "discount_pct"] = np.nan

    cols = ["order_id", "order_date", "ship_date", "region", "warehouse", "customer_id",
            "customer_segment", "part_id", "part_name", "category", "quantity", "unit_price",
            "discount_pct", "revenue", "delivery_status", "days_late"]
    out["order_date"] = out.order_date.dt.date
    out["ship_date"] = pd.to_datetime(out.ship_date).dt.date
    return out[cols]


# --------------------------------------------------------------------------
# 2. saas_subscriptions.csv - B2B SaaS, one row per account per month
# --------------------------------------------------------------------------
# Story: Starter plan list price rose from $29 to $39 per seat on 2025-03-01.
# Starter monthly churn jumped from ~2.5% to ~7% for Mar-May 2025, then eased.
# Pro and Enterprise churn stayed flat; Enterprise keeps expanding seats, so
# total MRR keeps growing even while account count falls. Accounts with many
# support tickets churn more in every plan.

PLANS = {"Starter": 29.0, "Pro": 79.0, "Enterprise": 149.0}


def make_saas(rng: np.random.Generator) -> pd.DataFrame:
    months = pd.period_range("2024-01", "2025-06", freq="M")
    regions = ["North America", "EMEA", "APAC", "LATAM"]
    region_p = [0.45, 0.30, 0.17, 0.08]
    industries = ["Software", "Retail", "Healthcare", "Manufacturing", "Finance", "Education"]
    channels = ["Self-serve", "Sales-led", "Partner"]

    accounts: list[dict] = []
    next_id = 1

    def new_account(month: pd.Period) -> dict:
        nonlocal next_id
        plan = rng.choice(list(PLANS), p=[0.58, 0.30, 0.12])
        seats = {"Starter": rng.integers(1, 6), "Pro": rng.integers(5, 26),
                 "Enterprise": rng.integers(25, 201)}[plan]
        channel = "Self-serve" if plan == "Starter" and rng.random() < 0.8 else rng.choice(channels, p=[0.3, 0.5, 0.2])
        acc = {"account_id": f"A{next_id:05d}", "plan": plan, "seats": int(seats),
               "region": rng.choice(regions, p=region_p), "industry": rng.choice(industries),
               "acquisition_channel": channel, "signup_month": month, "alive": True,
               "ticket_rate": float(rng.gamma(1.2, 0.8))}
        next_id += 1
        return acc

    for _ in range(2600):  # existing base at start
        a = new_account(months[0] - int(rng.integers(1, 30)))
        accounts.append(a)

    rows = []
    for m in months:
        for _ in range(int(rng.poisson(150))):
            accounts.append(new_account(m))
        for a in accounts:
            if not a["alive"]:
                continue
            plan = a["plan"]
            price = PLANS[plan]
            if plan == "Starter" and m >= pd.Period("2025-03", "M"):
                price = 39.0
            tickets = int(rng.poisson(a["ticket_rate"]))
            base_churn = {"Starter": 0.025, "Pro": 0.015, "Enterprise": 0.006}[plan]
            if plan == "Starter" and m in (pd.Period("2025-03", "M"), pd.Period("2025-04", "M"), pd.Period("2025-05", "M")):
                base_churn = 0.07
            elif plan == "Starter" and m == pd.Period("2025-06", "M"):
                base_churn = 0.04
            churn_p = base_churn * (1.8 if tickets >= 3 else 1.0)
            churned = (m > a["signup_month"]) and (rng.random() < churn_p)
            # seat expansion, mostly Enterprise
            if not churned and m > a["signup_month"]:
                if plan == "Enterprise" and rng.random() < 0.18:
                    a["seats"] += int(rng.integers(2, 15))
                elif plan == "Pro" and rng.random() < 0.06:
                    a["seats"] += int(rng.integers(1, 4))
            mrr = 0.0 if churned else round(a["seats"] * price, 2)
            rows.append({
                "month": m.start_time.date(), "account_id": a["account_id"], "plan": plan,
                "region": a["region"], "industry": a["industry"],
                "acquisition_channel": a["acquisition_channel"],
                "signup_month": a["signup_month"].start_time.date(),
                "seats": a["seats"], "price_per_seat": price, "mrr": mrr,
                "status": "Churned" if churned else ("New" if m == a["signup_month"] else "Active"),
                "support_tickets": tickets,
                "nps_score": int(np.clip(rng.normal(42 - 6 * tickets - (12 if churned else 0), 18), -100, 100))
                if rng.random() < 0.35 else None,
            })
            if churned:
                a["alive"] = False
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------
# 3. ecommerce_orders.csv - online home & apparel retailer, order lines
# --------------------------------------------------------------------------
# Story: from Feb 2025 the return rate in Apparel jumped (about 9% -> 27%),
# almost entirely on products from supplier "Northwind Textiles", with return
# reason "Size/fit issue". Net revenue (after returns) in Apparel fell even
# though gross sales held. A second, benign pattern: strong Nov-Dec seasonality
# and Email growing after a loyalty program launched in Oct 2024.

ECOM_CATS = {
    # category: (suppliers, price range, share, base return rate)
    "Apparel": (["Northwind Textiles", "Alder & Co", "Bluebird Wear"], (15, 120), 0.32, 0.09),
    "Footwear": (["Stride Supply", "Alder & Co"], (35, 180), 0.14, 0.11),
    "Home Decor": (["Oakline Home", "Lumen Living"], (10, 250), 0.22, 0.04),
    "Kitchen": (["Copperpot Goods", "Lumen Living"], (8, 300), 0.18, 0.03),
    "Beauty": (["Petal Labs"], (6, 70), 0.14, 0.02),
}
REASONS = ["Size/fit issue", "Damaged in transit", "Not as described", "Changed mind", "Arrived late"]


def make_ecommerce(rng: np.random.Generator) -> pd.DataFrame:
    months = pd.period_range("2024-01", "2025-06", freq="M")
    season = {1: 0.80, 2: 0.78, 3: 0.90, 4: 0.92, 5: 0.97, 6: 0.95,
              7: 0.93, 8: 0.98, 9: 0.96, 10: 1.05, 11: 1.45, 12: 1.65}
    countries = ["US", "CA", "UK", "DE", "AU"]
    country_p = [0.55, 0.12, 0.15, 0.10, 0.08]
    devices = ["Mobile", "Desktop", "Tablet"]

    products = []
    pid = 0
    for cat, (sups, (lo, hi), _, _) in ECOM_CATS.items():
        for s in sups:
            for _ in range(25):
                pid += 1
                products.append({"product_id": f"SKU-{pid:04d}", "category": cat, "supplier": s,
                                 "price": round(float(np.exp(rng.uniform(np.log(lo), np.log(hi)))), 2)})
    prod = pd.DataFrame(products)
    cat_names = list(ECOM_CATS)
    cat_p = np.array([ECOM_CATS[c][2] for c in cat_names])
    cat_p /= cat_p.sum()

    frames = []
    order_no = 500000
    for m in months:
        growth = 1 + 0.01 * (m.ordinal - months[0].ordinal)
        n_orders = int(rng.poisson(2700 * season[m.month] * growth))
        loyalty = m >= pd.Period("2024-10", "M")
        ch_names = ["Organic Search", "Paid Search", "Paid Social", "Email", "Direct", "Affiliate"]
        ch_p = np.array([0.26, 0.22, 0.16, 0.08 if not loyalty else 0.15, 0.20, 0.08])
        ch_p /= ch_p.sum()
        order_ids = np.arange(order_no, order_no + n_orders)
        order_no += n_orders
        lines_per = 1 + rng.poisson(0.5, n_orders)
        oid = np.repeat(order_ids, lines_per)
        n = len(oid)
        # order-level attributes
        o_day = rng.integers(0, m.days_in_month, n_orders)
        o_channel = rng.choice(ch_names, n_orders, p=ch_p)
        o_country = rng.choice(countries, n_orders, p=country_p)
        o_device = rng.choice(devices, n_orders, p=[0.58, 0.35, 0.07])
        o_new = rng.random(n_orders) < 0.38
        cust = rng.integers(1, 22000, n_orders)
        rep = lambda a: np.repeat(a, lines_per)  # noqa: E731

        cat = rng.choice(cat_names, n, p=cat_p)
        p_idx = np.array([rng.choice(prod.index[prod.category == c]) for c in cat])
        lines = prod.loc[p_idx].reset_index(drop=True)
        df = pd.DataFrame({
            "order_id": [f"WEB-{o}" for o in oid],
            "order_date": (m.start_time + pd.to_timedelta(rep(o_day), unit="D")).date,
            "customer_id": [f"U{c:05d}" for c in rep(cust)],
            "customer_type": np.where(rep(o_new), "New", "Returning"),
            "channel": rep(o_channel), "device": rep(o_device), "country": rep(o_country),
            "product_id": lines.product_id, "category": lines.category, "supplier": lines.supplier,
        })
        df["quantity"] = 1 + rng.poisson(0.3, n)
        df["unit_price"] = lines.price.to_numpy()
        promo = (m.month in (11, 12)) | (df.channel.to_numpy() == "Email")
        df["discount_pct"] = np.where(promo, rng.choice([0.1, 0.15, 0.2], n), rng.choice([0.0, 0.1], n, p=[0.85, 0.15]))
        df["gross_revenue"] = np.round(df.quantity * df.unit_price * (1 - df.discount_pct), 2)

        base_rr = np.array([ECOM_CATS[c][3] for c in df.category])
        defect = (m >= pd.Period("2025-02", "M")) & (df.supplier.to_numpy() == "Northwind Textiles")
        rr = np.where(defect, 0.62, base_rr)
        returned = rng.random(n) < rr
        reason = rng.choice(REASONS, n, p=[0.35, 0.15, 0.2, 0.22, 0.08])
        reason = np.where(defect & returned & (rng.random(n) < 0.9), "Size/fit issue", reason)
        df["returned"] = returned
        df["return_reason"] = np.where(returned, reason, None)
        df["refund_amount"] = np.where(returned, df.gross_revenue, 0.0)
        df["net_revenue"] = np.round(df.gross_revenue - df.refund_amount, 2)
        df["shipping_days"] = rng.integers(1, 8, n)
        frames.append(df)

    out = pd.concat(frames, ignore_index=True)
    out.insert(0, "line_id", np.arange(1, len(out) + 1))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[1] / "data"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    makers = {"parts_sales.csv": make_parts_sales, "saas_subscriptions.csv": make_saas,
              "ecommerce_orders.csv": make_ecommerce}
    for name, fn in makers.items():
        df = fn(np.random.default_rng(SEEDS[name]))
        df.to_csv(out / name, index=False)
        print(f"{name:26s} {len(df):>7,} rows  {df.shape[1]} cols")


if __name__ == "__main__":
    main()

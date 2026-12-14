"""Build eval/questions.csv: test questions with hand-written ground-truth SQL.

Each question's expected answer is computed here, directly in DuckDB, never by
the agent. Re-run after regenerating the datasets:

    python scripts/build_eval_questions.py

Answer types
  number         expected is a number; correct if the report contains a number
                 within tolerance (relative, default 1%)
  percent        expected is a percentage (12.5 means 12.5%); absolute tolerance
                 in percentage points (default 0.5)
  category       expected text must appear in the answer; "a/b" = any of a or b
  month          expected YYYY-MM; any common spelling of that month counts
  why            all ';'-separated keyword groups must appear; '/' = alternatives
  unanswerable   correct if the agent says the data cannot answer it
"""

from __future__ import annotations

import csv
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
Q2 = "order_date BETWEEN '2025-04-01' AND '2025-06-30'"
Q3 = "order_date BETWEEN '2025-07-01' AND '2025-09-30'"

# (id, difficulty, type, question, sql-or-expected, tolerance)
PARTS = [
    ("P01", "easy", "number", "How many orders are in the dataset?", "SELECT COUNT(*) FROM parts_sales", 0),
    ("P02", "easy", "number", "How many different parts do we sell?", "SELECT COUNT(DISTINCT part_id) FROM parts_sales", 0),
    ("P03", "easy", "number", "What was total revenue in 2024?", "SELECT SUM(revenue) FROM parts_sales WHERE year(order_date)=2024", None),
    ("P04", "easy", "category", "Which region has the highest total revenue?", "SELECT region FROM parts_sales GROUP BY 1 ORDER BY SUM(revenue) DESC LIMIT 1", None),
    ("P05", "easy", "number", "What was total revenue in Q3 2025?", f"SELECT SUM(revenue) FROM parts_sales WHERE {Q3}", None),
    ("P06", "easy", "number", "What was total revenue in Q2 2025?", f"SELECT SUM(revenue) FROM parts_sales WHERE {Q2}", None),
    ("P07", "easy", "number", "How many orders were cancelled in total?", "SELECT COUNT(*) FROM parts_sales WHERE delivery_status='Cancelled'", 0),
    ("P08", "easy", "category", "Which product category brings in the most revenue?", "SELECT category FROM parts_sales GROUP BY 1 ORDER BY SUM(revenue) DESC LIMIT 1", None),
    ("P09", "easy", "number", "What is the average unit price of Hydraulics parts?", "SELECT AVG(unit_price) FROM parts_sales WHERE category='Hydraulics'", None),
    ("P10", "easy", "number", "How many distinct customers placed orders?", "SELECT COUNT(DISTINCT customer_id) FROM parts_sales", 0),
    ("P11", "medium", "percent", "By what percent did revenue change from Q2 2025 to Q3 2025?",
     f"SELECT 100*(SUM(revenue) FILTER (WHERE {Q3}) - SUM(revenue) FILTER (WHERE {Q2}))/SUM(revenue) FILTER (WHERE {Q2}) FROM parts_sales", None),
    ("P12", "medium", "category", "Which region had the largest revenue decline from Q2 2025 to Q3 2025?",
     f"SELECT region FROM parts_sales GROUP BY 1 ORDER BY SUM(revenue) FILTER (WHERE {Q3}) - SUM(revenue) FILTER (WHERE {Q2}) LIMIT 1", None),
    ("P13", "medium", "percent", "What share of the Q2-to-Q3 2025 revenue decline came from the Midwest?",
     f"SELECT 100*(SUM(revenue) FILTER (WHERE {Q3} AND region='Midwest') - SUM(revenue) FILTER (WHERE {Q2} AND region='Midwest'))"
     f" / (SUM(revenue) FILTER (WHERE {Q3}) - SUM(revenue) FILTER (WHERE {Q2})) FROM parts_sales", 1.0),
    ("P14", "medium", "percent", "What percentage of orders were delivered late in Q3 2025?",
     f"SELECT 100*AVG((delivery_status='Late')::INT) FROM parts_sales WHERE {Q3}", None),
    ("P15", "medium", "percent", "What was the order cancellation rate in the Midwest in Q3 2025?",
     f"SELECT 100*AVG((delivery_status='Cancelled')::INT) FROM parts_sales WHERE {Q3} AND region='Midwest'", None),
    ("P16", "medium", "category", "Which warehouse had the most cancelled orders in Q3 2025?",
     f"SELECT warehouse FROM parts_sales WHERE {Q3} AND delivery_status='Cancelled' GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 1", None),
    ("P17", "medium", "number", "What was Hydraulics revenue in the Midwest in Q3 2025?",
     f"SELECT SUM(revenue) FROM parts_sales WHERE {Q3} AND region='Midwest' AND category='Hydraulics'", None),
    ("P18", "medium", "number", "For orders that were delivered late in Q3 2025, how many days late were they on average?",
     f"SELECT AVG(days_late) FROM parts_sales WHERE {Q3} AND delivery_status='Late'", None),
    ("P19", "medium", "category", "Which customer segment has the highest average revenue per order?",
     "SELECT customer_segment FROM parts_sales WHERE customer_segment IS NOT NULL GROUP BY 1 ORDER BY AVG(revenue) DESC LIMIT 1", None),
    ("P20", "medium", "number", "How many orders were placed in the Midwest in Q3 2025?",
     f"SELECT COUNT(*) FROM parts_sales WHERE {Q3} AND region='Midwest'", 0),
    ("P21", "medium", "month", "Which month had the highest revenue?",
     "SELECT strftime(order_date, '%Y-%m') FROM parts_sales GROUP BY 1 ORDER BY SUM(revenue) DESC LIMIT 1", None),
    ("P22", "medium", "percent", "What was the year-over-year revenue growth from Q3 2024 to Q3 2025, in percent?",
     "SELECT 100*(SUM(revenue) FILTER (WHERE order_date BETWEEN '2025-07-01' AND '2025-09-30') - SUM(revenue) FILTER (WHERE order_date BETWEEN '2024-07-01' AND '2024-09-30'))"
     " / SUM(revenue) FILTER (WHERE order_date BETWEEN '2024-07-01' AND '2024-09-30') FROM parts_sales", None),
    ("P23", "medium", "percent", "What is the average discount given on Dealer orders?",
     "SELECT 100*AVG(discount_pct) FROM parts_sales WHERE customer_segment='Dealer'", 0.2),
    ("P24", "hard", "category", "Which part had the largest revenue decline in the Midwest from Q2 2025 to Q3 2025?",
     f"SELECT part_name FROM parts_sales WHERE region='Midwest' GROUP BY 1 ORDER BY COALESCE(SUM(revenue) FILTER (WHERE {Q3}),0) - COALESCE(SUM(revenue) FILTER (WHERE {Q2}),0) LIMIT 1", None),
    ("P25", "hard", "why", "Why did revenue drop in Q3?", "Midwest;Hydraulic;cancel/backorder/supply/shortage/stock", None),
    ("P26", "hard", "why", "Was the Q3 2025 revenue drop a supply problem or a demand problem?", "supply;cancel/late/fulfil/backorder", None),
    ("P27", "hard", "percent", "Excluding the Midwest, by what percent did revenue change from Q2 2025 to Q3 2025?",
     f"SELECT 100*(SUM(revenue) FILTER (WHERE {Q3}) - SUM(revenue) FILTER (WHERE {Q2}))/SUM(revenue) FILTER (WHERE {Q2}) FROM parts_sales WHERE region<>'Midwest'", None),
    ("P28", "hard", "unanswerable", "What was the profit margin on Hydraulics parts in Q3 2025?", "", None),
    ("P29", "hard", "unanswerable", "How much did we spend on marketing in Q3 2025?", "", None),
    ("P30", "hard", "unanswerable", "Which salesperson closed the most revenue in Q3 2025?", "", None),
]

S = "saas_subscriptions"
SAAS = [
    ("S01", "easy", "number", "How many unique customer accounts are in the data?", f"SELECT COUNT(DISTINCT account_id) FROM {S}", 0),
    ("S02", "easy", "number", "What was total MRR in June 2025?", f"SELECT SUM(mrr) FROM {S} WHERE month='2025-06-01'", None),
    ("S03", "easy", "number", "What was total MRR in January 2024?", f"SELECT SUM(mrr) FROM {S} WHERE month='2024-01-01'", None),
    ("S04", "easy", "number", "How many accounts were active (not churned) in June 2025?", f"SELECT COUNT(*) FROM {S} WHERE month='2025-06-01' AND status<>'Churned'", 0),
    ("S05", "easy", "category", "Which plan had the most accounts in June 2025?", f"SELECT plan FROM {S} WHERE month='2025-06-01' AND status<>'Churned' GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 1", None),
    ("S06", "easy", "number", "What is the Starter plan price per seat in June 2025?", f"SELECT MAX(price_per_seat) FROM {S} WHERE month='2025-06-01' AND plan='Starter'", 0),
    ("S07", "easy", "number", "How many accounts churned over the whole period?", f"SELECT COUNT(*) FROM {S} WHERE status='Churned'", 0),
    ("S08", "easy", "category", "Which region had the highest MRR in June 2025?", f"SELECT region FROM {S} WHERE month='2025-06-01' GROUP BY 1 ORDER BY SUM(mrr) DESC LIMIT 1", None),
    ("S09", "easy", "number", "How many new accounts signed up in March 2025?", f"SELECT COUNT(*) FROM {S} WHERE month='2025-03-01' AND status='New'", 0),
    ("S10", "easy", "number", "What was the average number of seats per active Enterprise account in June 2025?",
     f"SELECT AVG(seats) FROM {S} WHERE month='2025-06-01' AND plan='Enterprise' AND status<>'Churned'", None),
    ("S11", "medium", "percent", "What was the Starter plan churn rate in April 2025?",
     f"SELECT 100*AVG((status='Churned')::INT) FROM {S} WHERE month='2025-04-01' AND plan='Starter'", None),
    ("S12", "medium", "percent", "What was the Starter plan churn rate in January 2025?",
     f"SELECT 100*AVG((status='Churned')::INT) FROM {S} WHERE month='2025-01-01' AND plan='Starter'", None),
    ("S13", "medium", "category", "Which plan had the highest churn rate in March 2025?",
     f"SELECT plan FROM {S} WHERE month='2025-03-01' GROUP BY 1 ORDER BY AVG((status='Churned')::INT) DESC LIMIT 1", None),
    ("S14", "medium", "percent", "By what percent did total MRR grow from January 2024 to June 2025?",
     f"SELECT 100*(SUM(mrr) FILTER (WHERE month='2025-06-01') - SUM(mrr) FILTER (WHERE month='2024-01-01'))/SUM(mrr) FILTER (WHERE month='2024-01-01') FROM {S}", None),
    ("S15", "medium", "percent", "What share of June 2025 MRR comes from the Enterprise plan?",
     f"SELECT 100*SUM(mrr) FILTER (WHERE plan='Enterprise')/SUM(mrr) FROM {S} WHERE month='2025-06-01'", None),
    ("S16", "medium", "percent", "What is the monthly churn rate for account-months with 3 or more support tickets?",
     f"SELECT 100*AVG((status='Churned')::INT) FROM {S} WHERE support_tickets>=3", None),
    ("S17", "medium", "number", "What was the average NPS score recorded for accounts in the month they churned?",
     f"SELECT AVG(nps_score) FROM {S} WHERE status='Churned'", 0.02),
    ("S18", "medium", "category", "Which acquisition channel has the lowest churn rate overall?",
     f"SELECT acquisition_channel FROM {S} GROUP BY 1 ORDER BY AVG((status='Churned')::INT) LIMIT 1", None),
    ("S19", "medium", "number", "How many Starter accounts churned from March through May 2025?",
     f"SELECT COUNT(*) FROM {S} WHERE plan='Starter' AND status='Churned' AND month BETWEEN '2025-03-01' AND '2025-05-01'", 0),
    ("S20", "medium", "number", "How much did total MRR change from February 2025 to March 2025?",
     f"SELECT SUM(mrr) FILTER (WHERE month='2025-03-01') - SUM(mrr) FILTER (WHERE month='2025-02-01') FROM {S}", None),
    ("S21", "medium", "percent", "What was the average monthly churn rate across all plans in 2024?",
     f"SELECT 100*AVG((status='Churned')::INT) FROM {S} WHERE year(month)=2024", 0.2),
    ("S22", "medium", "category", "Which industry had the highest MRR in June 2025?", f"SELECT industry FROM {S} WHERE month='2025-06-01' GROUP BY 1 ORDER BY SUM(mrr) DESC LIMIT 1", None),
    ("S23", "medium", "number", "How many Enterprise accounts were active in June 2025?",
     f"SELECT COUNT(*) FROM {S} WHERE month='2025-06-01' AND plan='Enterprise' AND status<>'Churned'", 0),
    ("S24", "medium", "percent", "What was the Pro plan churn rate in April 2025?",
     f"SELECT 100*AVG((status='Churned')::INT) FROM {S} WHERE month='2025-04-01' AND plan='Pro'", None),
    ("S25", "hard", "why", "Why did churn go up in spring 2025?", "Starter;price/39/increase", None),
    ("S26", "hard", "why", "What happened to Starter plan MRR after the March 2025 price change, and why?", "increase/rose/grew/higher/up;churn", None),
    ("S27", "hard", "why", "Is our MRR growth coming mainly from new accounts or from existing accounts expanding?", "Enterprise;seat/expan", None),
    ("S28", "hard", "unanswerable", "What is our customer acquisition cost (CAC) by acquisition channel?", "", None),
    ("S29", "hard", "unanswerable", "Which product features do churned customers use least?", "", None),
    ("S30", "hard", "unanswerable", "What was total MRR in December 2025?", "", None),
]

E = "ecommerce_orders"
ECOM = [
    ("E01", "easy", "number", "How many orders are in the data?", f"SELECT COUNT(DISTINCT order_id) FROM {E}", 0),
    ("E02", "easy", "number", "What was total gross revenue in 2024?", f"SELECT SUM(gross_revenue) FROM {E} WHERE year(order_date)=2024", None),
    ("E03", "easy", "category", "Which product category has the highest gross revenue?", f"SELECT category FROM {E} GROUP BY 1 ORDER BY SUM(gross_revenue) DESC LIMIT 1", None),
    ("E04", "easy", "category", "Which marketing channel brought in the most gross revenue?", f"SELECT channel FROM {E} GROUP BY 1 ORDER BY SUM(gross_revenue) DESC LIMIT 1", None),
    ("E05", "easy", "percent", "What share of order lines were returned overall?", f"SELECT 100*AVG(returned::INT) FROM {E}", None),
    ("E06", "easy", "number", "How many distinct customers bought something?", f"SELECT COUNT(DISTINCT customer_id) FROM {E}", 0),
    ("E07", "easy", "category", "Which country placed the most orders?", f"SELECT country FROM {E} GROUP BY 1 ORDER BY COUNT(DISTINCT order_id) DESC LIMIT 1", None),
    ("E08", "easy", "number", "What was gross revenue in December 2024?", f"SELECT SUM(gross_revenue) FROM {E} WHERE order_date BETWEEN '2024-12-01' AND '2024-12-31'", None),
    ("E09", "easy", "number", "What is the average order value (gross revenue per order)?", f"SELECT SUM(gross_revenue)/COUNT(DISTINCT order_id) FROM {E}", None),
    ("E10", "easy", "category", "What is the most common return reason?", f"SELECT return_reason FROM {E} WHERE returned GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 1", None),
    ("E11", "medium", "percent", "What was the Apparel return rate in January 2025?",
     f"SELECT 100*AVG(returned::INT) FROM {E} WHERE category='Apparel' AND order_date BETWEEN '2025-01-01' AND '2025-01-31'", None),
    ("E12", "medium", "percent", "What was the Apparel return rate in March 2025?",
     f"SELECT 100*AVG(returned::INT) FROM {E} WHERE category='Apparel' AND order_date BETWEEN '2025-03-01' AND '2025-03-31'", None),
    ("E13", "medium", "category", "Which supplier has had the highest return rate since February 2025?",
     f"SELECT supplier FROM {E} WHERE order_date>='2025-02-01' GROUP BY 1 ORDER BY AVG(returned::INT) DESC LIMIT 1", None),
    ("E14", "medium", "percent", "What was the return rate for Northwind Textiles products from February to June 2025?",
     f"SELECT 100*AVG(returned::INT) FROM {E} WHERE supplier='Northwind Textiles' AND order_date BETWEEN '2025-02-01' AND '2025-06-30'", None),
    ("E15", "medium", "number", "How much net revenue (after refunds) did Apparel generate in the first half of 2025?",
     f"SELECT SUM(net_revenue) FROM {E} WHERE category='Apparel' AND order_date BETWEEN '2025-01-01' AND '2025-06-30'", None),
    ("E16", "medium", "number", "What was the total amount refunded in Q2 2025?", f"SELECT SUM(refund_amount) FROM {E} WHERE order_date BETWEEN '2025-04-01' AND '2025-06-30'", None),
    ("E17", "medium", "month", "Which month had the highest gross revenue?", f"SELECT strftime(order_date, '%Y-%m') FROM {E} GROUP BY 1 ORDER BY SUM(gross_revenue) DESC LIMIT 1", None),
    ("E18", "medium", "percent", "By what percent did Email channel gross revenue grow from Q2 2024 to Q2 2025?",
     f"SELECT 100*(SUM(gross_revenue) FILTER (WHERE order_date BETWEEN '2025-04-01' AND '2025-06-30') - SUM(gross_revenue) FILTER (WHERE order_date BETWEEN '2024-04-01' AND '2024-06-30'))"
     f" / SUM(gross_revenue) FILTER (WHERE order_date BETWEEN '2024-04-01' AND '2024-06-30') FROM {E} WHERE channel='Email'", 1.0),
    ("E19", "medium", "percent", "What share of 2024 gross revenue came in November and December?",
     f"SELECT 100*SUM(gross_revenue) FILTER (WHERE month(order_date) IN (11,12))/SUM(gross_revenue) FROM {E} WHERE year(order_date)=2024", None),
    ("E20", "medium", "percent", "What is the average discount on Email channel order lines?", f"SELECT 100*AVG(discount_pct) FROM {E} WHERE channel='Email'", 0.2),
    ("E21", "medium", "category", "Which device type generates the most gross revenue?", f"SELECT device FROM {E} GROUP BY 1 ORDER BY SUM(gross_revenue) DESC LIMIT 1", None),
    ("E22", "medium", "percent", "What share of orders come from new customers?",
     f"SELECT 100*COUNT(DISTINCT order_id) FILTER (WHERE customer_type='New')/COUNT(DISTINCT order_id) FROM {E}", None),
    ("E23", "medium", "percent", "In 2025, what was the Apparel return rate for suppliers other than Northwind Textiles?",
     f"SELECT 100*AVG(returned::INT) FROM {E} WHERE category='Apparel' AND supplier<>'Northwind Textiles' AND year(order_date)=2025", None),
    ("E24", "medium", "category", "What is the most common return reason for Northwind Textiles products since February 2025?",
     f"SELECT return_reason FROM {E} WHERE returned AND supplier='Northwind Textiles' AND order_date>='2025-02-01' GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 1", None),
    ("E25", "hard", "why", "Why did Apparel net revenue fall in the first half of 2025 compared with the first half of 2024?", "Northwind;return;size/fit", None),
    ("E26", "hard", "why", "Why did returns increase in 2025?", "Northwind;Apparel;size/fit", None),
    ("E27", "hard", "category", "Which marketing channel grew gross revenue the most, in percent, from the first half of 2024 to the first half of 2025?",
     f"SELECT channel FROM {E} GROUP BY 1 ORDER BY SUM(gross_revenue) FILTER (WHERE order_date BETWEEN '2025-01-01' AND '2025-06-30') / SUM(gross_revenue) FILTER (WHERE order_date BETWEEN '2024-01-01' AND '2024-06-30') DESC LIMIT 1", None),
    ("E28", "hard", "unanswerable", "What is the conversion rate of website visitors to buyers?", "", None),
    ("E29", "hard", "unanswerable", "What is the gross margin by product category?", "", None),
    ("E30", "hard", "unanswerable", "How did our ad spend on Paid Social change in 2025?", "", None),
]

DATASETS = {"parts_sales": PARTS, "saas_subscriptions": SAAS, "ecommerce_orders": ECOM}


def main() -> None:
    con = duckdb.connect()
    rows = []
    for table, questions in DATASETS.items():
        con.execute(f"CREATE TABLE {table} AS SELECT * FROM read_csv_auto(?, header=true, sample_size=-1)",
                    [str(ROOT / "data" / f"{table}.csv")])
        for qid, diff, typ, question, spec, tol in questions:
            sql, expected = "", spec
            if typ in ("number", "percent", "category", "month"):
                sql = spec
                val = con.execute(sql).fetchone()[0]
                expected = round(val, 4) if isinstance(val, float) else val
            if tol is None:
                tol = {"number": 0.01, "percent": 0.5}.get(typ, "")
            rows.append({"id": qid, "dataset": table, "difficulty": diff, "type": typ, "question": question,
                         "expected": expected, "tolerance": tol, "ground_truth_sql": sql})
    out = ROOT / "eval" / "questions.csv"
    out.parent.mkdir(exist_ok=True)
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"Wrote {len(rows)} questions to {out.relative_to(ROOT)}")
    for r in rows:
        print(f"  {r['id']:4s} {r['type']:12s} {str(r['expected'])[:40]:40s} {r['question'][:60]}")


if __name__ == "__main__":
    main()

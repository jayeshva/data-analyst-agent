"""Run the agent on every eval question and score it.

    python eval/run_eval.py                       # all 90 questions
    python eval/run_eval.py --dataset parts_sales # one dataset
    python eval/run_eval.py --ids P25,S25 --workers 1
    python eval/run_eval.py --limit 5             # quick smoke run
    python eval/run_eval.py --provider gemini     # or: anthropic (default), sarvam

This calls the chosen model provider's API and costs money; the summary prints
the real total in the provider's currency (USD for Claude and Gemini, INR for Sarvam). Results are written to
eval/results/<timestamp>/ as results.csv, summary.md and per-question traces.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from analyst import AnalystAgent, DataStore  # noqa: E402
from analyst.config import SETTINGS  # noqa: E402
from analyst.llm import DEFAULT_PROVIDER, PROVIDERS  # noqa: E402
from analyst.evaluation import score  # noqa: E402


def run_one(q: dict, provider: str) -> dict:
    store = DataStore.from_csvs([ROOT / "data" / f"{q['dataset']}.csv"])
    agent = AnalystAgent(store, provider=provider)
    res = agent.run(q["question"])
    sc = score(q, res)
    trace = [{"kind": e.kind, **{k: v for k, v in e.data.items() if k not in ("artifact", "grounding")}}
             for e in res.events]
    return {
        "id": q["id"], "dataset": q["dataset"], "difficulty": q["difficulty"], "type": q["type"],
        "question": q["question"], "expected": q["expected"],
        "correct_answer": sc.correct_answer, "correct_reasoning": sc.correct_reasoning,
        "grounded": res.grounding.ok if res.grounding else None,
        "steps": res.tool_calls, "llm_calls": res.llm_calls, "seconds": round(res.elapsed_s, 1),
        "cost": round(res.cost, 4), "stop": res.stop, "detail": sc.detail,
        "headline": (res.report or {}).get("headline", res.final_text)[:300],
        "_trace": trace,
    }


def summarise(rows: list[dict], provider: str) -> str:
    cfg = PROVIDERS[provider]
    sym = {"USD": "$", "INR": "₹"}.get(cfg.pricing.currency, cfg.pricing.currency + " ")
    def pct(a, b):
        return f"{a}/{b} ({100 * a / b:.0f}%)" if b else "-"

    lines = [f"# Eval run {datetime.now():%Y-%m-%d %H:%M}", "",
             f"Provider {cfg.label}, model `{cfg.model}`, effort `{cfg.effort}`, step limit {SETTINGS.max_tool_calls}.", "",
             "| Slice | Correct answer | Correct reasoning | Avg steps | Avg time (s) | Avg cost |",
             "|---|---|---|---|---|---|"]
    slices = [("All", rows)]
    slices += [(d, [r for r in rows if r["dataset"] == d]) for d in sorted({r["dataset"] for r in rows})]
    slices += [(f"type: {t}", [r for r in rows if r["type"] == t]) for t in sorted({r["type"] for r in rows})]
    slices += [(f"difficulty: {t}", [r for r in rows if r["difficulty"] == t]) for t in ("easy", "medium", "hard")]
    for name, rs in slices:
        if not rs:
            continue
        n = len(rs)
        lines.append(
            f"| {name} | {pct(sum(r['correct_answer'] for r in rs), n)} | {pct(sum(r['correct_reasoning'] for r in rs), n)} | "
            f"{sum(r['steps'] for r in rs) / n:.1f} | {sum(r['seconds'] for r in rs) / n:.0f} | {sym}{sum(r['cost'] for r in rs) / n:.3f} |")
    total = sum(r["cost"] for r in rows)
    lines += ["", f"Total cost: {sym}{total:.2f} for {len(rows)} questions.", "", "## Misses", ""]
    for r in rows:
        if not r["correct_answer"]:
            lines.append(f"- **{r['id']}** {r['question']} - {r['detail']} (stop: {r['stop']})")
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset")
    ap.add_argument("--ids", help="comma-separated question ids")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--provider", default=DEFAULT_PROVIDER, choices=list(PROVIDERS))
    args = ap.parse_args()

    with (ROOT / "eval" / "questions.csv").open() as f:
        qs = list(csv.DictReader(f))
    if args.dataset:
        qs = [q for q in qs if q["dataset"] == args.dataset]
    if args.ids:
        wanted = set(args.ids.split(","))
        qs = [q for q in qs if q["id"] in wanted]
    if args.limit:
        qs = qs[: args.limit]
    if not qs:
        sys.exit("No questions selected.")

    out = ROOT / "eval" / "results" / f"{datetime.now():%Y%m%d-%H%M%S}-{args.provider}"
    (out / "traces").mkdir(parents=True)
    print(f"Running {len(qs)} questions on {args.provider} with {args.workers} workers -> {out.relative_to(ROOT)}")
    start = time.time()
    rows = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(run_one, q, args.provider): q for q in qs}
        for fut in as_completed(futures):
            q = futures[fut]
            try:
                r = fut.result()
            except Exception as e:  # noqa: BLE001 - one broken question must not kill the run
                r = {"id": q["id"], "dataset": q["dataset"], "difficulty": q["difficulty"], "type": q["type"],
                     "question": q["question"], "expected": q["expected"], "correct_answer": False,
                     "correct_reasoning": False, "grounded": None, "steps": 0, "llm_calls": 0, "seconds": 0,
                     "cost": 0, "stop": "crash", "detail": f"{type(e).__name__}: {e}", "headline": "", "_trace": []}
            (out / "traces" / f"{r['id']}.json").write_text(json.dumps(r.pop("_trace"), indent=1, default=str))
            rows.append(r)
            mark = "✓" if r["correct_answer"] else "✗"
            print(f"  {mark} {r['id']:4s} {r['steps']:>2} steps {r['seconds']:>5}s {r['cost']:.3f}  {r['detail'][:70]}")

    rows.sort(key=lambda r: r["id"])
    with (out / "results.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    summary = summarise(rows, args.provider)
    (out / "summary.md").write_text(summary)
    print("\n" + summary)
    print(f"Finished in {time.time() - start:.0f}s")


if __name__ == "__main__":
    main()

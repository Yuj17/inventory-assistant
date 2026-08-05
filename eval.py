"""Eval framework: run ingest.py against known test_cases/*.json fixtures and
score extraction accuracy (SKU matching, quantity, and anomaly detection).
Also tracks token usage/cost/latency per case so runs are comparable across
models — see compare_models.py for a side-by-side Opus vs Sonnet report."""

import json
import time
from pathlib import Path

from ingest import ingest_csv

TEST_CASES_DIR = Path(__file__).parent / "test_cases"

# Standard per-1M-token pricing. (Sonnet 5 has an introductory $2/$10 rate
# through 2026-08-31; we report the standard rate here since it's the
# durable number, and note the discount separately where it matters.)
PRICING_PER_MTOK = {
    "claude-opus-5": {"input": 5.00, "output": 25.00},
    "claude-sonnet-5": {"input": 3.00, "output": 15.00},
}


def _match_extracted_to_expected(expected_items: list[dict], extracted_items: list[dict]) -> list[dict]:
    """Pair each expected item with its best-matching extracted item.

    Matches on matched_sku_id first (including both being null), falling back
    to closest quantity among unused extracted items so a case still scores
    partial credit even when the model mis-identifies the SKU.
    """
    remaining = list(extracted_items)
    pairs = []

    for expected in expected_items:
        same_sku = [e for e in remaining if e.get("matched_sku_id") == expected["expected_sku_id"]]
        if same_sku:
            best = min(same_sku, key=lambda e: abs(e.get("quantity", 0) - expected["expected_quantity"]))
        elif remaining:
            best = min(remaining, key=lambda e: abs(e.get("quantity", 0) - expected["expected_quantity"]))
        else:
            best = None

        if best is not None:
            remaining.remove(best)
        pairs.append({"expected": expected, "actual": best})

    return pairs


def run_case(case_path: Path, model: str = "claude-opus-5") -> dict:
    case = json.loads(case_path.read_text())
    usage_log: list = []

    start = time.monotonic()
    # escalate=False: this eval measures one model's raw accuracy in
    # isolation (that's the whole point of the Opus-vs-Sonnet comparison) --
    # ingest_csv's default auto-escalation to a second model would silently
    # turn a "Sonnet" run into a Sonnet+Opus hybrid and invalidate the numbers.
    result = ingest_csv(case["csv"], model=model, escalate=False, usage_log=usage_log)
    elapsed = time.monotonic() - start

    extracted_items = result.get("items", [])
    pairs = _match_extracted_to_expected(case["expected_items"], extracted_items)

    sku_hits = quantity_hits = anomaly_hits = 0
    details = []
    for pair in pairs:
        expected, actual = pair["expected"], pair["actual"]
        sku_correct = actual is not None and actual.get("matched_sku_id") == expected["expected_sku_id"]
        quantity_correct = actual is not None and actual.get("quantity") == expected["expected_quantity"]
        anomaly_correct = actual is not None and actual.get("anomaly") == expected["expected_anomaly"]

        sku_hits += sku_correct
        quantity_hits += quantity_correct
        anomaly_hits += anomaly_correct
        details.append(
            {
                "expected": expected,
                "actual": actual,
                "sku_correct": sku_correct,
                "quantity_correct": quantity_correct,
                "anomaly_correct": anomaly_correct,
            }
        )

    total = len(case["expected_items"])
    input_tokens = sum(u.input_tokens for u in usage_log)
    output_tokens = sum(u.output_tokens for u in usage_log)
    pricing = PRICING_PER_MTOK.get(model, {"input": 0.0, "output": 0.0})
    cost_usd = (input_tokens / 1_000_000) * pricing["input"] + (output_tokens / 1_000_000) * pricing["output"]

    return {
        "case": case_path.stem,
        "description": case.get("description", ""),
        "model": model,
        "total_expected_items": total,
        "extracted_item_count": len(extracted_items),
        "sku_accuracy": sku_hits / total if total else 1.0,
        "quantity_accuracy": quantity_hits / total if total else 1.0,
        "anomaly_accuracy": anomaly_hits / total if total else 1.0,
        "elapsed_seconds": round(elapsed, 2),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cost_usd": round(cost_usd, 5),
        "details": details,
    }


def run_all(model: str = "claude-opus-5") -> list[dict]:
    case_paths = sorted(TEST_CASES_DIR.glob("*.json"))
    return [run_case(p, model=model) for p in case_paths]


def summarize(results: list[dict]) -> dict:
    n = len(results)
    return {
        "model": results[0]["model"] if results else None,
        "case_count": n,
        "avg_sku_accuracy": sum(r["sku_accuracy"] for r in results) / n,
        "avg_quantity_accuracy": sum(r["quantity_accuracy"] for r in results) / n,
        "avg_anomaly_accuracy": sum(r["anomaly_accuracy"] for r in results) / n,
        "total_input_tokens": sum(r["input_tokens"] for r in results),
        "total_output_tokens": sum(r["output_tokens"] for r in results),
        "total_cost_usd": round(sum(r["cost_usd"] for r in results), 5),
        "total_elapsed_seconds": round(sum(r["elapsed_seconds"] for r in results), 2),
    }


def print_report(results: list[dict]) -> None:
    model = results[0]["model"] if results else "?"
    print(f"Model: {model}")
    print(f"{'Case':32} {'SKU':>6} {'Qty':>6} {'Anom':>6} {'Time':>7} {'Cost':>9}")
    print("-" * 72)
    for r in results:
        print(
            f"{r['case']:32} {r['sku_accuracy']*100:5.0f}% {r['quantity_accuracy']*100:5.0f}% "
            f"{r['anomaly_accuracy']*100:5.0f}% {r['elapsed_seconds']:6.1f}s ${r['cost_usd']:.5f}"
        )

    s = summarize(results)
    print("-" * 72)
    print(
        f"{'OVERALL':32} {s['avg_sku_accuracy']*100:5.0f}% {s['avg_quantity_accuracy']*100:5.0f}% "
        f"{s['avg_anomaly_accuracy']*100:5.0f}% {s['total_elapsed_seconds']:6.1f}s ${s['total_cost_usd']:.5f}"
    )
    print(f"Total tokens: {s['total_input_tokens']} in / {s['total_output_tokens']} out")


if __name__ == "__main__":
    import sys

    model = sys.argv[1] if len(sys.argv) > 1 else "claude-opus-5"
    results = run_all(model=model)
    print_report(results)

    out_path = Path(__file__).parent / "eval_results.json"
    out_path.write_text(json.dumps(results, indent=2, ensure_ascii=False))
    print(f"\nFull results written to {out_path}")

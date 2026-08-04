"""Run the eval suite multiple times per model to check whether the accuracy
numbers are stable or a lucky single run. Prints a min/max/mean range per
metric and writes reproducibility_results.json.

Accepts optional prior run summaries (e.g. from an earlier eval.py /
compare_models.py run) via --seed so a repeat check doesn't have to throw
away data already paid for."""

import json
from pathlib import Path

from eval import run_all, summarize

TEST_CASES_DIR = Path(__file__).parent / "test_cases"
METRICS = ["avg_sku_accuracy", "avg_quantity_accuracy", "avg_anomaly_accuracy"]


def run_repeated(model: str, n_runs: int, seed_summaries: list[dict] | None = None) -> list[dict]:
    summaries = list(seed_summaries or [])
    for i in range(n_runs):
        print(f"  Run {len(summaries) + 1} for {model}...")
        results = run_all(model=model)
        summaries.append(summarize(results))
    return summaries


def variance_report(model: str, summaries: list[dict]) -> dict:
    report = {"model": model, "n_runs": len(summaries), "runs": summaries}
    for metric in METRICS:
        values = [s[metric] for s in summaries]
        report[metric] = {
            "min": min(values),
            "max": max(values),
            "mean": sum(values) / len(values),
            "values": values,
        }
    return report


def print_report(report: dict) -> None:
    print(f"\n{report['model']} — {report['n_runs']} runs")
    for metric in METRICS:
        m = report[metric]
        label = metric.replace("avg_", "").replace("_accuracy", "")
        spread = "" if m["min"] == m["max"] else f"  <- VARIANCE"
        print(f"  {label:10} min={m['min']*100:5.1f}%  max={m['max']*100:5.1f}%  "
              f"mean={m['mean']*100:5.1f}%{spread}")


if __name__ == "__main__":
    import sys

    # Opus already has one real data point from the earlier model comparison
    # run (100%/100%/100%); Sonnet already has one (100%/100%/88%). Seed with
    # those so this check adds evidence instead of throwing away paid-for
    # runs.
    seeds = {
        "claude-opus-5": [
            {"avg_sku_accuracy": 1.0, "avg_quantity_accuracy": 1.0, "avg_anomaly_accuracy": 1.0}
        ],
        "claude-sonnet-5": [
            {"avg_sku_accuracy": 1.0, "avg_quantity_accuracy": 1.0, "avg_anomaly_accuracy": 0.875}
        ],
    }

    plan = {"claude-opus-5": 2, "claude-sonnet-5": 1}
    if len(sys.argv) > 1:
        plan = {sys.argv[1]: int(sys.argv[2]) if len(sys.argv) > 2 else 2}

    all_reports = {}
    for model, n_runs in plan.items():
        print(f"=== {model}: {n_runs} additional run(s) ===")
        summaries = run_repeated(model, n_runs, seed_summaries=seeds.get(model))
        report = variance_report(model, summaries)
        all_reports[model] = report
        print_report(report)

    out_path = Path(__file__).parent / "reproducibility_results.json"
    out_path.write_text(json.dumps(all_reports, indent=2, ensure_ascii=False))
    print(f"\nWritten to {out_path}")

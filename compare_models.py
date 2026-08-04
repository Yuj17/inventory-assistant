"""Run the eval suite against multiple models and report accuracy, cost, and
latency side by side. Answers the natural follow-up question: "does this
need Opus, or would Sonnet do?" Writes model_comparison.json."""

import json
from pathlib import Path

from eval import run_all, summarize

MODELS = ["claude-opus-5", "claude-sonnet-5"]


def compare(models: list[str] = MODELS) -> dict:
    per_model = {}
    for model in models:
        print(f"\n=== Running eval suite on {model} ===")
        results = run_all(model=model)
        per_model[model] = {"results": results, "summary": summarize(results)}
    return per_model


def print_comparison(per_model: dict) -> None:
    print("\n" + "=" * 78)
    print(f"{'Model':22} {'SKU':>6} {'Qty':>6} {'Anom':>6} {'Time':>8} {'Cost':>10}")
    print("-" * 78)
    for model, data in per_model.items():
        s = data["summary"]
        print(
            f"{model:22} {s['avg_sku_accuracy']*100:5.0f}% {s['avg_quantity_accuracy']*100:5.0f}% "
            f"{s['avg_anomaly_accuracy']*100:5.0f}% {s['total_elapsed_seconds']:7.1f}s "
            f"${s['total_cost_usd']:.5f}"
        )
    print("=" * 78)

    models = list(per_model.keys())
    if len(models) == 2:
        a, b = models
        cost_a, cost_b = per_model[a]["summary"]["total_cost_usd"], per_model[b]["summary"]["total_cost_usd"]
        if cost_a and cost_b:
            cheaper, pricier = (a, b) if cost_a < cost_b else (b, a)
            ratio = per_model[pricier]["summary"]["total_cost_usd"] / per_model[cheaper]["summary"]["total_cost_usd"]
            print(f"{cheaper} was {ratio:.1f}x cheaper than {pricier} on this suite "
                  f"(8 tiny CSVs — the ratio holds roughly regardless of scale since "
                  f"it's driven by per-token pricing, not fixed overhead).")


if __name__ == "__main__":
    per_model = compare()
    print_comparison(per_model)

    out_path = Path(__file__).parent / "model_comparison.json"
    out_path.write_text(json.dumps(per_model, indent=2, ensure_ascii=False))
    print(f"\nFull comparison written to {out_path}")

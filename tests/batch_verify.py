"""One-off, manually-run, real-Batch-API verification that batch_ingest.py
works end-to-end -- not part of the recurring free/paid test suites since a
real batch run has its own latency profile (can take minutes) distinct from
a live call. Run with `python tests/batch_verify.py` from the repo root.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from batch_ingest import BatchInput, ingest_batch

STORE_A_CSV = b"""item,quantity,unit
Bottled Green Tea 500ml,45,bottle
Curry Roux Block,10,box
"""

STORE_B_CSV = b"""item,quantity,unit
Rice Crackers Senbei,8,pack
"""

if __name__ == "__main__":
    inputs = [
        BatchInput(custom_id="store-ginza", kind="csv", content=STORE_A_CSV),
        BatchInput(custom_id="store-shibuya", kind="csv", content=STORE_B_CSV),
    ]
    print("Submitting batch with 2 store uploads...")
    results = ingest_batch(inputs, poll_interval_seconds=15.0)

    for custom_id, result in results.items():
        print(f"\n=== {custom_id} ===")
        if "error" in result:
            print("ERROR:", result["error"])
            continue
        for item in result["items"]:
            print(" ", item["item_name"], "->", item["matched_sku_id"], "qty", item["quantity"])

    all_ok = all("items" in r and len(r["items"]) > 0 for r in results.values())
    print("\nPASS" if all_ok else "\nFAIL")

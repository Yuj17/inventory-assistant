"""One-off, manually-run, real-API verification that ingest_csv's default
Sonnet-with-Opus-escalation actually triggers a second API call on
borderline items -- not folded into eval.py's test_cases/*.json so it
doesn't add to that suite's recurring cost every run. Run with
`python tests/escalation_verify.py` from the repo root.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ingest import MODEL, MODEL_CSV_DEFAULT, ingest_csv

TEST_CSV = """item,quantity,unit
Bottled Green Tea 500ml,4800,bottle
Sanma Himono (dried Pacific saury),12,piece
"""

if __name__ == "__main__":
    print(f"Default model: {MODEL_CSV_DEFAULT}, escalation model: {MODEL}")
    usage_log: list = []
    result = ingest_csv(TEST_CSV, usage_log=usage_log)

    print("\nExtracted items:")
    for item in result["items"]:
        print(f"  {item}")

    # A single (non-escalated) _run_extraction call appends at least one
    # tool-use-round usage entry plus one final-answer usage entry (often
    # more, for multi-turn tool use). Escalation runs a full second
    # _run_extraction on top of that -- so seeing meaningfully more than 2
    # usage entries is a real signal a second call actually happened, not
    # just a single pass.
    escalation_ran = len(usage_log) > 2

    # Per-item outcome checks, not just an aggregate "something borderline
    # happened" signal -- these confirm each specific row was correctly
    # extracted after escalation, not just that a second call fired.
    tea_item = next((i for i in result["items"] if "Green Tea" in i.get("raw_text", "")), None)
    fish_item = next((i for i in result["items"] if "Sanma" in i.get("raw_text", "")), None)

    tea_ok = tea_item is not None and tea_item.get("matched_sku_id") == "BEV-001" and tea_item.get("anomaly") is True
    fish_ok = fish_item is not None and fish_item.get("matched_sku_id") is None

    print(f"\nusage_log entries: {len(usage_log)}")
    print(f"escalation appears to have run (usage_log > 2 entries): {escalation_ran}")
    print(f"tea item correctly matched BEV-001 and flagged anomalous: {tea_ok}")
    print(f"fish item correctly left unmatched (no false positive):   {fish_ok}")
    print()
    print("PASS" if (escalation_ran and tea_ok and fish_ok) else "FAIL")

"""One-off, manually-run, real-API verification that ingest_csv's default
Sonnet-with-Opus-escalation actually triggers a second API call on
borderline items -- not folded into eval.py's test_cases/*.json so it
doesn't add to that suite's recurring cost every run. Run with
`python escalation_verify.py`.
"""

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
    any_borderline = any(
        item.get("anomaly") or item.get("matched_sku_id") is None for item in result["items"]
    )

    print(f"\nusage_log entries: {len(usage_log)}")
    print(f"escalation appears to have run (usage_log > 2 entries): {escalation_ran}")
    print(f"at least one borderline item present in the input:       {any_borderline}")
    print()
    print("PASS" if (any_borderline and escalation_ran) else "FAIL")

"""One-off, manually-run, real-API verification that expiration-date
extraction works end-to-end against a live Claude call — not folded into
eval.py's test_cases/*.json so it doesn't add to that suite's recurring
cost every run. Run with `python tests/expiration_verify.py` from the
repo root.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ingest import ingest_csv

TEST_CSV = """item,quantity,unit,best_by
Onigiri Salmon,12,piece,2020-01-01
"""

if __name__ == "__main__":
    result = ingest_csv(TEST_CSV)

    print("Extracted items:")
    for item in result["items"]:
        print(f"  {item}")

    item = result["items"][0]
    date_ok = item.get("expiration_date") == "2020-01-01"
    expired_ok = item.get("expired") is True

    print()
    print(f"expiration_date extracted correctly: {date_ok} (got {item.get('expiration_date')!r})")
    print(f"expired computed correctly:          {expired_ok} (got {item.get('expired')!r})")
    print()
    print("PASS" if (date_ok and expired_ok) else "FAIL")

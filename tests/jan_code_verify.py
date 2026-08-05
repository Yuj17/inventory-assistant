"""One-off, manually-run, real-API verification that the barcode/JAN
matching feature works end-to-end against a live Claude call — not folded
into eval.py's test_cases/*.json so it doesn't add to that suite's
recurring cost every run. Run with `python tests/jan_code_verify.py`
from the repo root.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ingest import ingest_image

FIXTURE_PATH = Path(__file__).resolve().parent.parent / "test_cases" / "images" / "shelf_tag_with_barcode.png"
EXPECTED_JAN_CODE = "4500000000018"
EXPECTED_SKU_ID = "BEV-001"

if __name__ == "__main__":
    usage_log: list = []
    result = ingest_image(str(FIXTURE_PATH))

    print("Extracted items:")
    for item in result["items"]:
        print(f"  {item}")

    item = result["items"][0]
    jan_ok = item.get("jan_code") == EXPECTED_JAN_CODE
    sku_ok = item.get("matched_sku_id") == EXPECTED_SKU_ID

    print()
    print(f"jan_code extracted correctly: {jan_ok} (got {item.get('jan_code')!r})")
    print(f"matched_sku_id correct:       {sku_ok} (got {item.get('matched_sku_id')!r})")
    print()
    print("PASS" if (jan_ok and sku_ok) else "FAIL")

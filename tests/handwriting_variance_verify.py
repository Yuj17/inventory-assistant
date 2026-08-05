"""One-off, manually-run, real-API scored check for the handwriting +
regional-vocabulary case a larger grocer's fresh case would actually hit:
seasonal/regional fish and produce a convenience-store-oriented SKU
database was never built to include. Not folded into eval.py's
test_cases/*.json (CSV-only, per its own docstring) so it doesn't add
vision cost to that suite's recurring run. Run with
`python tests/handwriting_variance_verify.py` from the repo root.

This tests precision, not just recall: an unfamiliar item name should
correctly land as unmapped (matched_sku_id is None) rather than getting
fuzzy-matched to something it isn't -- a false-positive match is worse
than an honest unmapped, since it would silently misrepresent a genuinely
new product as an existing one. One row (a colloquial name for salmon
onigiri) IS a real catalog item, as a positive control that a name
variant of something real still resolves correctly.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ingest import ingest_image
from test_cases.generate_mock_sheet import REGIONAL_OUT_PATH, generate_regional_variance

EXPECTED_ROW_COUNT = 3
POSITIVE_CONTROL_SKU = "DLY-001"  # しゃけおにぎり -> Onigiri Rice Ball (Salmon)

if __name__ == "__main__":
    if not REGIONAL_OUT_PATH.exists():
        generate_regional_variance()

    result = ingest_image(str(REGIONAL_OUT_PATH))
    items = result["items"]

    print("Extracted items:")
    for item in items:
        print(f"  {item}")

    count_ok = len(items) == EXPECTED_ROW_COUNT

    # Positive control: a colloquial name for a real catalog item should
    # still resolve, despite the name variance.
    positive = next((i for i in items if i.get("matched_sku_id") == POSITIVE_CONTROL_SKU), None)
    positive_ok = positive is not None

    # Negative controls: genuinely novel regional fish/produce names must
    # NOT be fuzzy-matched to an unrelated existing SKU. Every item other
    # than the positive control should be unmapped.
    others = [i for i in items if i is not positive]
    false_positives = [i for i in others if i.get("matched_sku_id") is not None]
    no_false_positives = len(false_positives) == 0 and len(others) == EXPECTED_ROW_COUNT - 1

    print()
    print(f"extracted expected row count ({EXPECTED_ROW_COUNT}):  {count_ok} (got {len(items)})")
    print(f"positive control matched {POSITIVE_CONTROL_SKU}:      {positive_ok}")
    print(f"no false-positive matches on novel items: {no_false_positives}")
    if false_positives:
        print(f"  false positives: {false_positives}")
    print()
    print("PASS" if (count_ok and positive_ok and no_false_positives) else "FAIL")

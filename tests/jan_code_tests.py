"""Free (zero API cost) correctness tests for the JAN/barcode matching
primitives in ingest.py: checksum generation, exact-match lookup, and local
barcode decoding against the committed shelf-tag fixture. Run with
`python tests/jan_code_tests.py` from the repo root.
"""

import sys
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from generate_jan_codes import _ean13_check_digit, generate_jan_code
from ingest import (
    _apply_jan_code_overrides,
    build_jan_code_index,
    decode_barcodes,
    load_sku_database,
    lookup_sku_by_jan_code,
)

_REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURE_PATH = _REPO_ROOT / "test_cases" / "images" / "shelf_tag_with_barcode.png"
BARCODE_FREE_IMAGE_PATH = _REPO_ROOT / "test_cases" / "images" / "mock_count_sheet.png"


def test_generated_codes_are_valid_and_unique():
    sku_db = load_sku_database()
    codes = [s["jan_code"] for s in sku_db]
    assert len(codes) == len(set(codes)), "duplicate jan_codes in sku_database.json"
    for code in codes:
        assert len(code) == 13 and code.isdigit(), f"malformed jan_code: {code}"
        assert _ean13_check_digit(code[:12]) == code[12], f"bad checksum: {code}"


def test_generate_jan_code_is_deterministic():
    assert generate_jan_code(1) == generate_jan_code(1)
    assert generate_jan_code(1) != generate_jan_code(2)


def test_build_jan_code_index_skips_nulls():
    fake_db = [
        {"sku_id": "A", "jan_code": "4500000000018"},
        {"sku_id": "B", "jan_code": None},
        {"sku_id": "C"},  # missing key entirely
    ]
    index = build_jan_code_index(fake_db)
    assert index == {"4500000000018": "A"}


def test_lookup_sku_by_jan_code_hit_and_miss():
    sku_db = load_sku_database()
    index = build_jan_code_index(sku_db)
    any_code = next(iter(index))
    hit = lookup_sku_by_jan_code(any_code, sku_db, index)
    assert hit is not None and hit["jan_code"] == any_code

    miss = lookup_sku_by_jan_code("0000000000000", sku_db, index)
    assert miss is None


def test_decode_barcodes_finds_real_barcode():
    if not FIXTURE_PATH.exists():
        raise AssertionError(
            f"{FIXTURE_PATH} missing — run test_cases/generate_barcode_fixture.py first"
        )
    codes = decode_barcodes(FIXTURE_PATH.read_bytes())
    assert codes == ["4500000000018"], f"expected the known fixture code, got {codes}"


def test_decode_barcodes_empty_on_barcode_free_image():
    if not BARCODE_FREE_IMAGE_PATH.exists():
        raise AssertionError(f"{BARCODE_FREE_IMAGE_PATH} missing")
    codes = decode_barcodes(BARCODE_FREE_IMAGE_PATH.read_bytes())
    assert codes == [], f"expected no barcodes in a handwritten count sheet, got {codes}"


def test_decode_barcodes_never_raises_on_garbage():
    codes = decode_barcodes(b"this is not an image at all")
    assert codes == []


def test_jan_code_override_corrects_a_wrong_fuzzy_match():
    """The exact scenario the override exists for: Claude's fuzzy lookup_sku
    guessed the wrong SKU, but a correct jan_code was extracted alongside
    it. No API call needed — this exercises _apply_jan_code_overrides
    directly against a synthetic result, proving the override (not fuzzy
    matching) is what fixes matched_sku_id."""
    sku_db = load_sku_database()
    index = build_jan_code_index(sku_db)
    real_code = next(iter(index))
    correct_sku_id = index[real_code]
    wrong_sku_id = next(s["sku_id"] for s in sku_db if s["sku_id"] != correct_sku_id)

    fake_result = {
        "items": [
            {"matched_sku_id": wrong_sku_id, "jan_code": real_code, "item_name": "x"},
            {"matched_sku_id": wrong_sku_id, "jan_code": None, "item_name": "y"},
        ]
    }
    corrected = _apply_jan_code_overrides(fake_result, sku_db, index)
    assert corrected["items"][0]["matched_sku_id"] == correct_sku_id, (
        "override should have corrected the wrong fuzzy match"
    )
    assert corrected["items"][1]["matched_sku_id"] == wrong_sku_id, (
        "an item with no jan_code should be left untouched"
    )


TESTS: list[Callable[[], None]] = [
    test_generated_codes_are_valid_and_unique,
    test_generate_jan_code_is_deterministic,
    test_build_jan_code_index_skips_nulls,
    test_lookup_sku_by_jan_code_hit_and_miss,
    test_decode_barcodes_finds_real_barcode,
    test_decode_barcodes_empty_on_barcode_free_image,
    test_decode_barcodes_never_raises_on_garbage,
    test_jan_code_override_corrects_a_wrong_fuzzy_match,
]


def run() -> int:
    failures = 0
    for test in TESTS:
        try:
            test()
        except Exception as exc:
            failures += 1
            print(f"FAIL  {test.__name__:45} -> {type(exc).__name__}: {exc}")
        else:
            print(f"PASS  {test.__name__:45}")
    print(f"\n{len(TESTS) - failures}/{len(TESTS)} tests passed.")
    return failures


if __name__ == "__main__":
    sys.exit(1 if run() else 0)

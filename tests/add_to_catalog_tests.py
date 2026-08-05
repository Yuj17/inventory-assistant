"""Free (zero API cost) correctness tests for the inline "add to catalog"
flow: an unmapped item's stable item_index, the SKU-onboarding ID assignment
it drives, and persisting a corrected match back into a saved run. Run with
`python tests/add_to_catalog_tests.py` from the repo root. Does not call
Claude — import_sku_catalog itself (the one piece that does) is exercised
only by manual/paid verification, same practice as the barcode and
expiration features.
"""

import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from catalog_export import build_catalog
from history import HISTORY_DIR, load_run, save_run, update_result
from sku_import import merge_into_database

TEST_RUN_PREFIX = "add-to-catalog-unit-test"

FAKE_SKU_DB = [
    {
        "sku_id": "BEV-001",
        "name_en": "Cola 500ml",
        "name_ja": "コーラ 500ml",
        "description_en": "Cola.",
        "description_ja": "コーラ。",
        "category": "beverages",
        "unit": "bottle",
        "retail_price_jpy": 150,
        "jan_code": None,
    }
]


def _fresh_run(ingest_result: dict) -> str:
    return save_run("csv", f"{TEST_RUN_PREFIX}.csv", b"item,qty\nx,1\n", ingest_result)


def _cleanup(run_id: str) -> None:
    run_dir = HISTORY_DIR / run_id
    if run_dir.exists():
        shutil.rmtree(run_dir)


def test_unmapped_items_carry_their_original_item_index():
    ingest_result = {
        "items": [
            {"raw_text": "cola", "matched_sku_id": "BEV-001", "quantity": 5, "anomaly": False},
            {"raw_text": "mystery fish", "matched_sku_id": None, "quantity": 3, "anomaly": False},
            {"raw_text": "unknown snack", "matched_sku_id": None, "quantity": 2, "anomaly": False},
        ]
    }
    catalog = build_catalog(ingest_result, sku_db=FAKE_SKU_DB)
    assert len(catalog["unmapped_items"]) == 2
    assert catalog["unmapped_items"][0]["item_index"] == 1
    assert catalog["unmapped_items"][1]["item_index"] == 2


def test_merge_into_database_assigns_deterministic_id_on_a_temp_db():
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "sku_database.json"
        db_path.write_text(json.dumps({"skus": FAKE_SKU_DB}))
        new_sku = {
            "name_en": "Regional Fish", "name_ja": "地魚", "aliases": [],
            "category": "deli", "unit": "piece", "typical_par": 10,
            "low_stock_threshold": 2, "unit_cost_jpy": 300, "retail_price_jpy": 500,
            "description_en": "Fresh regional fish.", "description_ja": "地元の魚。",
            "jan_code": None,
        }
        updated = merge_into_database([new_sku], sku_db_path=db_path)
        assert len(updated) == 2
        assert updated[-1]["sku_id"].startswith("DEL-")
        # persisted to disk, not just returned
        reloaded = json.loads(db_path.read_text())
        assert len(reloaded["skus"]) == 2


def test_update_result_persists_a_corrected_match():
    run_id = _fresh_run({"items": [{"raw_text": "mystery fish", "matched_sku_id": None}]})
    try:
        patched = {"items": [{"raw_text": "mystery fish", "matched_sku_id": "DEL-001"}]}
        update_result(run_id, patched)
        reloaded = load_run(run_id)
        assert reloaded["result"]["items"][0]["matched_sku_id"] == "DEL-001"
    finally:
        _cleanup(run_id)


def test_update_result_unknown_run_raises():
    try:
        update_result("nonexistent-run-id-xyz", {"items": []})
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError for an unknown run_id")


def test_patched_item_moves_from_unmapped_to_catalog_items_on_rebuild():
    ingest_result = {
        "items": [{"raw_text": "regional fish", "matched_sku_id": None, "quantity": 4, "anomaly": False}]
    }
    catalog = build_catalog(ingest_result, sku_db=FAKE_SKU_DB)
    assert len(catalog["unmapped_items"]) == 1
    assert catalog["catalog_items"] == []

    # Simulate what app.py does after a successful onboard: patch the
    # matched item's matched_sku_id, then rebuild against an sku_db that
    # now has the new SKU.
    ingest_result["items"][0]["matched_sku_id"] = "DEL-001"
    grown_sku_db = FAKE_SKU_DB + [
        {
            "sku_id": "DEL-001", "name_en": "Regional Fish", "name_ja": "地魚",
            "description_en": "Fresh regional fish.", "description_ja": "地元の魚。",
            "category": "deli", "unit": "piece", "retail_price_jpy": 500, "jan_code": None,
        }
    ]
    catalog = build_catalog(ingest_result, sku_db=grown_sku_db)
    assert catalog["unmapped_items"] == []
    assert len(catalog["catalog_items"]) == 1
    assert catalog["catalog_items"][0]["sku_id"] == "DEL-001"


TESTS: list[Callable[[], None]] = [
    test_unmapped_items_carry_their_original_item_index,
    test_merge_into_database_assigns_deterministic_id_on_a_temp_db,
    test_update_result_persists_a_corrected_match,
    test_update_result_unknown_run_raises,
    test_patched_item_moves_from_unmapped_to_catalog_items_on_rebuild,
]


def run() -> int:
    failures = 0
    for test in TESTS:
        try:
            test()
        except Exception as exc:
            failures += 1
            print(f"FAIL  {test.__name__:55} -> {type(exc).__name__}: {exc}")
        else:
            print(f"PASS  {test.__name__:55}")
    print(f"\n{len(TESTS) - failures}/{len(TESTS)} tests passed.")
    return failures


if __name__ == "__main__":
    sys.exit(1 if run() else 0)

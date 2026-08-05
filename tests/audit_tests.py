"""Free (zero API cost) correctness tests for the resolution audit trail:
who cleared or rejected a held-back item, and when. Run with
`python tests/audit_tests.py` from the repo root.
"""

import shutil
import sys
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import history
from catalog_export import build_catalog

TEST_RUN_PREFIX = "audit-unit-test"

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
    },
    {
        "sku_id": "SNK-001",
        "name_en": "Chips",
        "name_ja": "ポテトチップス",
        "description_en": "Chips.",
        "description_ja": "ポテトチップス。",
        "category": "snacks",
        "unit": "bag",
        "retail_price_jpy": 200,
        "jan_code": None,
    },
]


def _fresh_run() -> str:
    run_id = history.save_run("csv", f"{TEST_RUN_PREFIX}.csv", b"item,qty\nx,1\n", {"items": []})
    return run_id


def _cleanup(run_id: str) -> None:
    run_dir = history.HISTORY_DIR / run_id
    if run_dir.exists():
        shutil.rmtree(run_dir)


def test_save_and_list_resolutions_for_one_run():
    run_id = _fresh_run()
    try:
        history.save_resolution(run_id, 0, "approved", "Alice", "confirmed with manager")
        history.save_resolution(run_id, 1, "rejected", "Alice")
        resolutions = history.list_resolutions(run_id)
        assert len(resolutions) == 2
        by_index = {r["item_index"]: r for r in resolutions}
        assert by_index[0]["decision"] == "approved"
        assert by_index[0]["note"] == "confirmed with manager"
        assert by_index[1]["decision"] == "rejected"
        assert by_index[1]["note"] is None
    finally:
        _cleanup(run_id)


def test_list_resolutions_empty_for_unresolved_run():
    run_id = _fresh_run()
    try:
        assert history.list_resolutions(run_id) == []
    finally:
        _cleanup(run_id)


def test_save_resolution_unknown_run_raises():
    try:
        history.save_resolution("nonexistent-run-id-xyz", 0, "approved", "Alice")
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError for an unknown run_id")


def test_list_all_resolutions_spans_multiple_runs():
    run_a = _fresh_run()
    run_b = _fresh_run()
    try:
        history.save_resolution(run_a, 0, "approved", "Alice")
        history.save_resolution(run_b, 0, "rejected", "Bob")
        all_resolutions = history.list_all_resolutions()
        run_ids_seen = {r["run_id"] for r in all_resolutions}
        assert run_a in run_ids_seen and run_b in run_ids_seen
        # newest-first
        timestamps = [r["timestamp"] for r in all_resolutions]
        assert timestamps == sorted(timestamps, reverse=True)
    finally:
        _cleanup(run_a)
        _cleanup(run_b)


def test_resolutions_persist_to_disk_as_json():
    run_id = _fresh_run()
    try:
        history.save_resolution(run_id, 0, "approved", "Alice")
        resolutions_path = history.HISTORY_DIR / run_id / "resolutions.json"
        assert resolutions_path.exists()
        # A second call appends rather than overwriting
        history.save_resolution(run_id, 1, "approved", "Alice")
        assert len(history.list_resolutions(run_id)) == 2
    finally:
        _cleanup(run_id)


def test_resolution_survives_held_for_review_reordering():
    """Regression test for a real bug: keying a resolution by its position
    within held_for_review (rather than by item_index, its stable position
    in the original ingest_result["items"]) can silently misattribute an
    old resolution to a different item once "add to catalog" changes which
    items are held and in what order on a rebuild. Reproduces exactly that
    sequence and confirms item_index survives it correctly."""
    ingest_result = {
        "items": [
            # Starts unmapped (no match yet) -- excluded from held_for_review
            # entirely on the first build_catalog call.
            {"raw_text": "mystery snack", "matched_sku_id": None, "quantity": 3, "anomaly": True},
            # Already matched and anomalous -- held_for_review[0] on the
            # first call.
            {"raw_text": "cola", "matched_sku_id": "BEV-001", "quantity": 400, "anomaly": True},
        ]
    }
    run_id = _fresh_run()
    try:
        first_catalog = build_catalog(ingest_result, sku_db=FAKE_SKU_DB)
        assert len(first_catalog["held_for_review"]) == 1
        cola_item_index = first_catalog["held_for_review"][0]["item_index"]
        assert cola_item_index == 1

        history.save_resolution(run_id, cola_item_index, "approved", "Alice")

        # Simulate "add to catalog": the mystery snack gets matched to a
        # real SKU (it was already anomaly=True), so it's now ALSO held --
        # and, being earlier in ingest_result["items"], it lands FIRST in
        # the rebuilt held_for_review list, shifting cola from bucket
        # position 0 to bucket position 1.
        ingest_result["items"][0]["matched_sku_id"] = "SNK-001"
        second_catalog = build_catalog(ingest_result, sku_db=FAKE_SKU_DB)
        assert len(second_catalog["held_for_review"]) == 2
        assert second_catalog["held_for_review"][0]["sku_id"] == "SNK-001"
        assert second_catalog["held_for_review"][1]["sku_id"] == "BEV-001"

        existing_resolutions = {r["item_index"]: r for r in history.list_resolutions(run_id)}
        snack_entry = second_catalog["held_for_review"][0]
        cola_entry = second_catalog["held_for_review"][1]

        # The snack (newly held, never resolved) must NOT pick up Alice's
        # resolution just because it's now sitting at bucket position 0 --
        # that's the exact misattribution the old held_index scheme risked.
        assert existing_resolutions.get(snack_entry["item_index"]) is None
        # Cola's actual resolution must still be found, keyed by its real
        # item_index (1), regardless of which bucket position it's now at.
        assert existing_resolutions.get(cola_entry["item_index"])["resolved_by"] == "Alice"
    finally:
        _cleanup(run_id)


TESTS: list[Callable[[], None]] = [
    test_save_and_list_resolutions_for_one_run,
    test_list_resolutions_empty_for_unresolved_run,
    test_save_resolution_unknown_run_raises,
    test_list_all_resolutions_spans_multiple_runs,
    test_resolutions_persist_to_disk_as_json,
    test_resolution_survives_held_for_review_reordering,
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

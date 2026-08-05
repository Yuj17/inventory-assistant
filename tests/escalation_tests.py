"""Free (zero API cost) correctness tests for the Sonnet-default /
Opus-escalation logic in ingest.py: which items count as "borderline," and
whether the splice-back-in logic correctly replaces the right items after a
second-look re-extraction. Run with `python tests/escalation_tests.py` from
the repo root. Does not call Claude — the actual escalation API call is
exercised only by manual/paid verification (escalation_verify.py), same
practice as the barcode and expiration features.
"""

import sys
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ingest import _borderline_indices, _is_borderline, _splice_escalated_items


def test_anomalous_item_is_borderline():
    item = {"anomaly": True, "matched_sku_id": "BEV-001"}
    assert _is_borderline(item) is True


def test_unmatched_item_is_borderline():
    item = {"anomaly": False, "matched_sku_id": None}
    assert _is_borderline(item) is True


def test_clean_matched_item_is_not_borderline():
    item = {"anomaly": False, "matched_sku_id": "BEV-001"}
    assert _is_borderline(item) is False


def test_anomalous_and_unmatched_item_is_borderline():
    item = {"anomaly": True, "matched_sku_id": None}
    assert _is_borderline(item) is True


def test_borderline_indices_finds_correct_positions():
    items = [
        {"anomaly": False, "matched_sku_id": "A"},
        {"anomaly": True, "matched_sku_id": "B"},
        {"anomaly": False, "matched_sku_id": "C"},
        {"anomaly": False, "matched_sku_id": None},
    ]
    assert _borderline_indices(items) == [1, 3]


def test_borderline_indices_empty_when_nothing_borderline():
    items = [{"anomaly": False, "matched_sku_id": "A"}, {"anomaly": False, "matched_sku_id": "B"}]
    assert _borderline_indices(items) == []


def test_splice_escalated_items_replaces_by_position():
    items = [
        {"raw_text": "cola", "anomaly": False, "matched_sku_id": "BEV-001"},
        {"raw_text": "mystery fish", "anomaly": False, "matched_sku_id": None},
        {"raw_text": "chips", "anomaly": True, "matched_sku_id": "SNK-001"},
    ]
    indices = _borderline_indices(items)  # [1, 2]
    escalated_items = [
        {"raw_text": "mystery fish", "anomaly": False, "matched_sku_id": "DEL-009", "store_id": None},
        {"raw_text": "chips", "anomaly": False, "matched_sku_id": "SNK-001", "store_id": None},
    ]
    result = _splice_escalated_items(items, indices, escalated_items)
    assert result[0]["matched_sku_id"] == "BEV-001"  # untouched, wasn't borderline
    assert result[1]["matched_sku_id"] == "DEL-009"  # escalated read wins
    assert result[2]["anomaly"] is False  # escalated read overturned the anomaly flag


def test_splice_escalated_items_preserves_store_id_when_escalation_input_had_none():
    items = [{"raw_text": "mystery fish", "anomaly": False, "matched_sku_id": None, "store_id": "Yokohama"}]
    escalated_items = [{"raw_text": "mystery fish", "anomaly": False, "matched_sku_id": "DEL-009", "store_id": None}]
    result = _splice_escalated_items(items, [0], escalated_items)
    assert result[0]["store_id"] == "Yokohama"


def test_splice_escalated_items_keeps_escalated_store_id_when_present():
    items = [{"raw_text": "x", "anomaly": False, "matched_sku_id": None, "store_id": "Yokohama"}]
    escalated_items = [{"raw_text": "x", "anomaly": False, "matched_sku_id": "DEL-009", "store_id": "Shibuya"}]
    result = _splice_escalated_items(items, [0], escalated_items)
    assert result[0]["store_id"] == "Shibuya"


def test_splice_escalated_items_declines_to_splice_on_count_mismatch():
    items = [
        {"raw_text": "a", "anomaly": False, "matched_sku_id": None},
        {"raw_text": "b", "anomaly": False, "matched_sku_id": None},
    ]
    # Escalated re-extraction returned fewer items than requested -- a sign
    # the model merged or dropped a row, so positional correspondence can no
    # longer be trusted. Must not crash, and must not guess: every borderline
    # item is left as its original (imperfect but not misattributed) read,
    # not just the ones "covered" by the shorter list.
    escalated_items = [{"raw_text": "a", "anomaly": False, "matched_sku_id": "SKU-1", "store_id": None}]
    result = _splice_escalated_items(items, [0, 1], escalated_items)
    assert result[0]["matched_sku_id"] is None  # NOT overwritten -- count mismatch, don't guess
    assert result[1]["matched_sku_id"] is None


TESTS: list[Callable[[], None]] = [
    test_anomalous_item_is_borderline,
    test_unmatched_item_is_borderline,
    test_clean_matched_item_is_not_borderline,
    test_anomalous_and_unmatched_item_is_borderline,
    test_borderline_indices_finds_correct_positions,
    test_borderline_indices_empty_when_nothing_borderline,
    test_splice_escalated_items_replaces_by_position,
    test_splice_escalated_items_preserves_store_id_when_escalation_input_had_none,
    test_splice_escalated_items_keeps_escalated_store_id_when_present,
    test_splice_escalated_items_declines_to_splice_on_count_mismatch,
]


def run() -> int:
    failures = 0
    for test in TESTS:
        try:
            test()
        except Exception as exc:
            failures += 1
            print(f"FAIL  {test.__name__:60} -> {type(exc).__name__}: {exc}")
        else:
            print(f"PASS  {test.__name__:60}")
    print(f"\n{len(TESTS) - failures}/{len(TESTS)} tests passed.")
    return failures


if __name__ == "__main__":
    sys.exit(1 if run() else 0)

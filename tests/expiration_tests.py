"""Free (zero API cost) correctness tests for expiration/best-by date
handling: the deterministic date-math in ingest.py's
_apply_expiration_status, and the hold-routing it feeds in
catalog_export.py's build_catalog. Run with
`python tests/expiration_tests.py` from the repo root.
"""

import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from catalog_export import build_catalog
from ingest import _apply_expiration_status, load_sku_database

REFERENCE = date(2026, 6, 15)


def _item(expiration_date, **overrides):
    base = {
        "raw_text": "x",
        "matched_sku_id": None,
        "item_name": "x",
        "quantity": 1,
        "unit": "unit",
        "anomaly": False,
        "anomaly_reason": None,
        "expiration_date": expiration_date,
    }
    base.update(overrides)
    return base


def test_past_date_is_expired():
    result = {"items": [_item((REFERENCE - timedelta(days=1)).isoformat())]}
    out = _apply_expiration_status(result, reference_date=REFERENCE)
    assert out["items"][0]["expired"] is True


def test_future_date_is_not_expired():
    result = {"items": [_item((REFERENCE + timedelta(days=1)).isoformat())]}
    out = _apply_expiration_status(result, reference_date=REFERENCE)
    assert out["items"][0]["expired"] is False


def test_todays_date_is_not_expired():
    """'Good through this date' convention: the reference date itself is
    not yet past it."""
    result = {"items": [_item(REFERENCE.isoformat())]}
    out = _apply_expiration_status(result, reference_date=REFERENCE)
    assert out["items"][0]["expired"] is False


def test_malformed_date_is_unknown_not_crash():
    result = {"items": [_item("not-a-date")]}
    out = _apply_expiration_status(result, reference_date=REFERENCE)
    assert out["items"][0]["expired"] is None


def test_missing_date_is_unknown():
    result = {"items": [_item(None)]}
    out = _apply_expiration_status(result, reference_date=REFERENCE)
    assert out["items"][0]["expired"] is None


def test_expired_item_held_even_without_anomaly():
    """The actual point of the feature: an item with a sane, non-anomalous
    count still gets held back if it's past its date."""
    sku_db = load_sku_database()
    sku_id = sku_db[0]["sku_id"]
    result = {
        "items": [
            _item(
                (REFERENCE - timedelta(days=1)).isoformat(),
                matched_sku_id=sku_id,
                quantity=5,
            )
        ]
    }
    out = _apply_expiration_status(result, reference_date=REFERENCE)
    catalog = build_catalog(out, sku_db=sku_db)
    assert len(catalog["catalog_items"]) == 0
    assert len(catalog["held_for_review"]) == 1
    assert catalog["held_for_review"][0]["hold_reasons"] == ["expired"]


def test_anomaly_and_expired_both_recorded():
    sku_db = load_sku_database()
    sku_id = sku_db[0]["sku_id"]
    result = {
        "items": [
            _item(
                (REFERENCE - timedelta(days=1)).isoformat(),
                matched_sku_id=sku_id,
                quantity=999,
                anomaly=True,
                anomaly_reason="way over typical_par",
            )
        ]
    }
    out = _apply_expiration_status(result, reference_date=REFERENCE)
    catalog = build_catalog(out, sku_db=sku_db)
    reasons = catalog["held_for_review"][0]["hold_reasons"]
    assert set(reasons) == {"anomaly", "expired"}


TESTS: list[Callable[[], None]] = [
    test_past_date_is_expired,
    test_future_date_is_not_expired,
    test_todays_date_is_not_expired,
    test_malformed_date_is_unknown_not_crash,
    test_missing_date_is_unknown,
    test_expired_item_held_even_without_anomaly,
    test_anomaly_and_expired_both_recorded,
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

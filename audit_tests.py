"""Free (zero API cost) correctness tests for the resolution audit trail:
who cleared or rejected a held-back item, and when. Run with
`python audit_tests.py`.
"""

import shutil
import sys
from pathlib import Path
from typing import Callable

import history

TEST_RUN_PREFIX = "audit-unit-test"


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
        by_index = {r["held_index"]: r for r in resolutions}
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


TESTS: list[Callable[[], None]] = [
    test_save_and_list_resolutions_for_one_run,
    test_list_resolutions_empty_for_unresolved_run,
    test_save_resolution_unknown_run_raises,
    test_list_all_resolutions_spans_multiple_runs,
    test_resolutions_persist_to_disk_as_json,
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

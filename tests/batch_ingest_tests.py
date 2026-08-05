"""Free (zero API cost) correctness tests for batch_ingest.py's local,
deterministic pieces: building the initial request content per item, and
routing an invalid item straight to an error without ever submitting a
batch. The actual multi-round Batch API state machine (tool_phase ->
final_phase -> done) can only be verified against a real batch run --
see batch_verify.py, not duplicated here. Run with
`python tests/batch_ingest_tests.py` from the repo root.
"""

import sys
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from batch_ingest import BatchInput, _build_initial_content
from ingest import EmptyInputError, InvalidImageError, build_jan_code_index, load_sku_database

_REPO_ROOT = Path(__file__).resolve().parent.parent
BARCODE_FIXTURE = _REPO_ROOT / "test_cases" / "images" / "shelf_tag_with_barcode.png"
BARCODE_FREE_IMAGE = _REPO_ROOT / "test_cases" / "images" / "mock_count_sheet.png"

SKU_DB = load_sku_database()
JAN_INDEX = build_jan_code_index(SKU_DB)


def test_csv_input_builds_a_single_text_block():
    item = BatchInput(custom_id="store-a", kind="csv", content=b"item,quantity,unit\ncola,10,bottle\n")
    content = _build_initial_content(item, SKU_DB, JAN_INDEX)
    assert len(content) == 1
    assert content[0]["type"] == "text"
    assert "cola,10,bottle" in content[0]["text"]


def test_empty_csv_input_raises_before_any_batch_submission():
    item = BatchInput(custom_id="store-a", kind="csv", content=b"")
    try:
        _build_initial_content(item, SKU_DB, JAN_INDEX)
    except EmptyInputError:
        pass
    else:
        raise AssertionError("expected EmptyInputError for empty CSV content")


def test_corrupted_image_input_raises_before_any_batch_submission():
    item = BatchInput(custom_id="store-a", kind="image", content=b"not a real image")
    try:
        _build_initial_content(item, SKU_DB, JAN_INDEX)
    except InvalidImageError:
        pass
    else:
        raise AssertionError("expected InvalidImageError for corrupted image content")


def test_image_input_builds_image_and_text_blocks():
    item = BatchInput(
        custom_id="store-a", kind="image",
        content=BARCODE_FREE_IMAGE.read_bytes(), image_suffix=".png",
    )
    content = _build_initial_content(item, SKU_DB, JAN_INDEX)
    types = [block["type"] for block in content]
    assert types[0] == "image"
    assert "text" in types
    # No barcode in this fixture -- no extra hint block beyond image + text.
    assert len(content) == 2


def test_image_with_barcode_adds_a_hint_block():
    item = BatchInput(
        custom_id="store-a", kind="image",
        content=BARCODE_FIXTURE.read_bytes(), image_suffix=".png",
    )
    content = _build_initial_content(item, SKU_DB, JAN_INDEX)
    assert len(content) == 3
    hint_text = content[2]["text"]
    assert "Barcode(s) detected" in hint_text


TESTS: list[Callable[[], None]] = [
    test_csv_input_builds_a_single_text_block,
    test_empty_csv_input_raises_before_any_batch_submission,
    test_corrupted_image_input_raises_before_any_batch_submission,
    test_image_input_builds_image_and_text_blocks,
    test_image_with_barcode_adds_a_hint_block,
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

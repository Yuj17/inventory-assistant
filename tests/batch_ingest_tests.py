"""Free (zero API cost) correctness tests for batch_ingest.py's local,
deterministic pieces: building the initial request content per item,
routing an invalid item straight to an error without ever submitting a
batch, per-item result handling for one round (_process_round_result,
using fake result objects so no real batch call is needed -- covering
the tool_use/final-answer/error/max_tokens branches without a live
API call), the MAX_TOOL_ITERATIONS cutoff's message-structure fix
(_force_final_phase, a regression test for a real bug a review found:
appending the final-answer instruction as a brand-new message would
have violated the Messages API's role alternation), and duplicate
custom_id rejection (a second real bug the same review found: a
collision used to silently overwrite and drop an item with no error).
What's still only verified against a real batch, not duplicated here,
is the actual round-by-round loop and the Batch API's own behavior --
see batch_verify.py. Run with `python tests/batch_ingest_tests.py`
from the repo root.
"""

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from batch_ingest import (
    BatchInput,
    _ItemState,
    _build_initial_content,
    _force_final_phase,
    _process_round_result,
    ingest_batch,
)
from ingest import (
    EmptyInputError,
    IngestError,
    InvalidImageError,
    build_jan_code_index,
    build_sku_search_index,
    load_sku_database,
)

_REPO_ROOT = Path(__file__).resolve().parent.parent
BARCODE_FIXTURE = _REPO_ROOT / "test_cases" / "images" / "shelf_tag_with_barcode.png"
BARCODE_FREE_IMAGE = _REPO_ROOT / "test_cases" / "images" / "mock_count_sheet.png"

SKU_DB = load_sku_database()
JAN_INDEX = build_jan_code_index(SKU_DB)
SEARCH_INDEX = build_sku_search_index(SKU_DB)


def _fake_response(content, stop_reason):
    return SimpleNamespace(content=content, stop_reason=stop_reason)


def _fake_result(result_type, message=None):
    return SimpleNamespace(type=result_type, message=message)


def _fresh_state(last_message=None):
    state = _ItemState(custom_id="store-a")
    state.messages = [last_message] if last_message else [{"role": "user", "content": []}]
    return state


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


def test_process_round_result_non_succeeded_type_is_done_with_error():
    result = _fake_result("errored")
    state = _fresh_state()
    destination, state = _process_round_result(result, state, False, SKU_DB, SEARCH_INDEX)
    assert destination == "done"
    assert state.error == "Batch request errored"


def test_process_round_result_max_tokens_is_done_with_error():
    response = _fake_response(content=[], stop_reason="max_tokens")
    result = _fake_result("succeeded", message=response)
    state = _fresh_state()
    destination, state = _process_round_result(result, state, False, SKU_DB, SEARCH_INDEX)
    assert destination == "done"
    assert "cut off" in state.error


def test_process_round_result_tool_use_routes_to_tool_phase():
    tool_block = SimpleNamespace(type="tool_use", name="lookup_sku", input={"query": "cola"}, id="tu_1")
    response = _fake_response(content=[tool_block], stop_reason="tool_use")
    result = _fake_result("succeeded", message=response)
    state = _fresh_state()
    destination, state = _process_round_result(result, state, False, SKU_DB, SEARCH_INDEX)
    assert destination == "tool"
    # An assistant turn (the response) then a user turn (the tool_result) got appended.
    assert state.messages[-2]["role"] == "assistant"
    assert state.messages[-1]["role"] == "user"
    assert state.messages[-1]["content"][0]["type"] == "tool_result"
    assert state.messages[-1]["content"][0]["tool_use_id"] == "tu_1"


def test_process_round_result_non_tool_use_in_tool_phase_routes_to_final_phase():
    response = _fake_response(content=[SimpleNamespace(type="text", text="ok")], stop_reason="end_turn")
    result = _fake_result("succeeded", message=response)
    state = _fresh_state()
    destination, state = _process_round_result(result, state, False, SKU_DB, SEARCH_INDEX)
    assert destination == "final"
    assert "Now output the final" in state.messages[-1]["content"]


def test_process_round_result_final_round_parses_json():
    text_block = SimpleNamespace(type="text", text='{"items": []}')
    response = _fake_response(content=[text_block], stop_reason="end_turn")
    result = _fake_result("succeeded", message=response)
    state = _fresh_state()
    destination, state = _process_round_result(result, state, True, SKU_DB, SEARCH_INDEX)
    assert destination == "done"
    assert state.error is None
    assert state.result == {"items": []}


def test_process_round_result_final_round_malformed_json_is_an_error():
    text_block = SimpleNamespace(type="text", text="not json")
    response = _fake_response(content=[text_block], stop_reason="end_turn")
    result = _fake_result("succeeded", message=response)
    state = _fresh_state()
    destination, state = _process_round_result(result, state, True, SKU_DB, SEARCH_INDEX)
    assert destination == "done"
    assert "could not be parsed as JSON" in state.error


def test_force_final_phase_appends_to_existing_turn_not_a_new_message():
    # Regression test: an item forced out of tool_phase past
    # MAX_TOOL_ITERATIONS has a tool_result turn as its last message (role
    # "user"). Appending the final-answer instruction as a brand-new user
    # message would create two consecutive user turns with no assistant
    # turn between them -- invalid under the Messages API's strict role
    # alternation. It must be merged into the existing turn's content
    # instead.
    tool_result_turn = {
        "role": "user",
        "content": [{"type": "tool_result", "tool_use_id": "tu_1", "content": "[]"}],
    }
    state = _fresh_state(last_message=tool_result_turn)
    message_count_before = len(state.messages)

    forced = _force_final_phase({"store-a": state})

    assert len(forced["store-a"].messages) == message_count_before  # no new message
    content = forced["store-a"].messages[-1]["content"]
    assert content[0]["type"] == "tool_result"  # original block preserved
    assert content[-1]["type"] == "text"  # instruction appended to the same turn
    assert "Now output the final" in content[-1]["text"]


def test_ingest_batch_rejects_duplicate_custom_id_before_submitting_anything():
    inputs = [
        BatchInput(custom_id="store-a", kind="csv", content=b"item,quantity,unit\ncola,1,bottle\n"),
        BatchInput(custom_id="store-a", kind="csv", content=b"item,quantity,unit\nchips,2,bag\n"),
    ]
    try:
        ingest_batch(inputs)
    except IngestError as exc:
        assert "store-a" in str(exc)
    else:
        raise AssertionError("expected IngestError for a duplicate custom_id")


TESTS: list[Callable[[], None]] = [
    test_csv_input_builds_a_single_text_block,
    test_empty_csv_input_raises_before_any_batch_submission,
    test_corrupted_image_input_raises_before_any_batch_submission,
    test_image_input_builds_image_and_text_blocks,
    test_image_with_barcode_adds_a_hint_block,
    test_process_round_result_non_succeeded_type_is_done_with_error,
    test_process_round_result_max_tokens_is_done_with_error,
    test_process_round_result_tool_use_routes_to_tool_phase,
    test_process_round_result_non_tool_use_in_tool_phase_routes_to_final_phase,
    test_process_round_result_final_round_parses_json,
    test_process_round_result_final_round_malformed_json_is_an_error,
    test_force_final_phase_appends_to_existing_turn_not_a_new_message,
    test_ingest_batch_rejects_duplicate_custom_id_before_submitting_anything,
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

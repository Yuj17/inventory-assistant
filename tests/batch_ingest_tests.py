"""Free (zero API cost) correctness tests for batch_ingest.py's local,
deterministic pieces: building the initial request content per item,
routing an invalid item straight to an error without ever submitting a
batch, per-item result handling for one round (_process_round_result,
using fake result objects so no real batch call is needed -- covering
the tool_use/final-answer/error/max_tokens branches without a live
API call), and three real bugs a review found and fixed:

1. _force_final_phase -- an item forced past MAX_TOOL_ITERATIONS used
   to be submitted with no completion instruction at all (its last
   message was a bare tool_result turn, relying solely on
   output_config's format constraint). Now the instruction is appended
   as an extra content block on that same turn.
2. ingest_batch's duplicate-custom_id check -- a collision used to
   silently overwrite one item's state with another's and drop the
   first from the output with no error.
3. _reconcile_round -- the round loop used to trust the batch's
   results to exactly match what was submitted, with no cross-check;
   a missing result would silently vanish, and an unexpected
   custom_id in the results would crash the whole run.

What's still only verified against a real batch, not duplicated here,
is the Batch API's own behavior (does it really return exactly what
_reconcile_round assumes) -- see batch_verify.py. Run with
`python tests/batch_ingest_tests.py` from the repo root.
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
    _reconcile_round,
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
    # "user"). The bug: no completion instruction was ever attached to it --
    # the item was submitted relying solely on output_config's format
    # constraint, with nothing telling the model to stop and answer now.
    # The fix appends the instruction as an extra content block on that
    # SAME turn (per the Messages API's documented ordering: tool_result
    # blocks first, any text after, within one turn) rather than as a
    # second, separate user-role message -- which would be a distinct
    # problem of its own (no assistant turn between two user messages
    # violates role alternation), not the bug that was actually present.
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
    # sku_db_path deliberately points nowhere: the duplicate check must be
    # the very first thing that runs. If it were ever removed or moved
    # after the sku_db read, this test should fail fast and locally
    # (FileNotFoundError) rather than silently proceed all the way to a
    # real network call to the Batch API -- a nonexistent path makes that
    # the case either way, instead of relying on this test alone to catch
    # a regression before it costs money.
    bogus_sku_db_path = Path("/nonexistent/sku_database.json")
    try:
        ingest_batch(inputs, sku_db_path=bogus_sku_db_path)
    except IngestError as exc:
        assert "store-a" in str(exc)
    else:
        raise AssertionError("expected IngestError for a duplicate custom_id")


def _final_text_result(text):
    response = _fake_response(content=[SimpleNamespace(type="text", text=text)], stop_reason="end_turn")
    return _fake_result("succeeded", message=response)


def test_reconcile_round_missing_result_becomes_an_explicit_error():
    # Two items submitted this round (one tool_phase, one final_phase),
    # but the batch only returns a result for one of them.
    tool_state = _fresh_state()
    final_state = _fresh_state()
    tool_phase = {"store-a": tool_state}
    final_phase = {"store-b": final_state}
    results = {"store-b": _final_text_result('{"items": []}')}

    next_tool, next_final, newly_done = _reconcile_round(
        tool_phase, final_phase, results, SKU_DB, SEARCH_INDEX
    )

    assert next_tool == {}
    assert next_final == {}
    assert "store-b" in newly_done and newly_done["store-b"].error is None
    assert "store-a" in newly_done
    assert newly_done["store-a"].error == "No result returned for this item in the batch response."


def test_reconcile_round_ignores_an_unexpected_custom_id_in_results():
    # The batch returns a result for a custom_id that was never submitted
    # this round -- must not crash, must not appear anywhere in the output.
    state = _fresh_state()
    final_phase = {"store-a": state}
    results = {
        "store-a": _final_text_result('{"items": []}'),
        "store-unexpected": _final_text_result('{"items": []}'),
    }

    next_tool, next_final, newly_done = _reconcile_round(
        {}, final_phase, results, SKU_DB, SEARCH_INDEX
    )

    all_cids = set(next_tool) | set(next_final) | set(newly_done)
    assert "store-unexpected" not in all_cids
    assert newly_done["store-a"].error is None


def test_reconcile_round_routes_tool_and_final_items_correctly_together():
    tool_block = SimpleNamespace(type="tool_use", name="lookup_sku", input={"query": "cola"}, id="tu_1")
    tool_response = _fake_response(content=[tool_block], stop_reason="tool_use")
    final_response = _fake_response(
        content=[SimpleNamespace(type="text", text='{"items": []}')], stop_reason="end_turn"
    )
    tool_phase = {"store-a": _fresh_state()}
    final_phase = {"store-b": _fresh_state()}
    results = {
        "store-a": _fake_result("succeeded", message=tool_response),
        "store-b": _fake_result("succeeded", message=final_response),
    }

    next_tool, next_final, newly_done = _reconcile_round(
        tool_phase, final_phase, results, SKU_DB, SEARCH_INDEX
    )

    assert "store-a" in next_tool
    assert "store-b" in newly_done
    assert next_final == {}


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
    test_reconcile_round_missing_result_becomes_an_explicit_error,
    test_reconcile_round_ignores_an_unexpected_custom_id_in_results,
    test_reconcile_round_routes_tool_and_final_items_correctly_together,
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

"""Nightly, chain-scale ingestion via Anthropic's Batch API.

The live path in ingest.py is right for a human watching the Streamlit UI
and wanting an answer in seconds. It's the wrong shape for a chain doing
counts across dozens of stores overnight, where nothing needs a response
in real time and the Batch API's 50% cost cut applies to every request.

The one real complication: Batch API requests are single, stateless
Messages API calls -- there's no multi-turn tool loop within one submission
the way there is on the live path (see ingest.py's `while True` loop in
_run_extraction). So a multi-turn extraction (extract -> call lookup_sku ->
read the result -> maybe extract more -> final structured output) becomes
several *sequential batches*, one per turn, each submitted only for the
items that still need that turn -- items that finish early (no tool_use
needed, or fewer rounds than others) drop out of later rounds rather than
waiting on the slowest item in the batch.

Deliberately reuses ingest.py's SYSTEM_PROMPT, LOOKUP_SKU_TOOL,
OUTPUT_SCHEMA, MAX_TOOL_ITERATIONS, and lookup_sku_candidates rather than
duplicating them -- the extraction logic itself is identical to the live
path; only how requests get submitted changes. Same reason
catalog_export.py needs zero changes: it's a pure function over the
extracted JSON, indifferent to whether that JSON came from a live call or
a batch result.
"""

import base64
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import anthropic
from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
from anthropic.types.messages.batch_create_params import Request

from ingest import (
    LOOKUP_SKU_TOOL,
    MAX_TOKENS,
    MAX_TOOL_ITERATIONS,
    MODEL,
    OUTPUT_SCHEMA,
    SKU_DB_PATH,
    SYSTEM_PROMPT,
    IngestError,
    _apply_expiration_status,
    _apply_jan_code_overrides,
    _build_barcode_hint_content_block,
    build_jan_code_index,
    build_sku_search_index,
    decode_barcodes,
    decode_csv_bytes,
    lookup_sku_candidates,
    validate_image_bytes,
)

client = anthropic.Anthropic()

_MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


@dataclass
class BatchInput:
    """One store's upload for a batch run. custom_id must be unique within
    the batch -- it's how a result gets matched back to its input, since
    the Batch API returns results in arbitrary order."""

    custom_id: str
    kind: Literal["csv", "image"]
    content: bytes
    image_suffix: str = ".png"  # only used when kind == "image"


@dataclass
class _ItemState:
    custom_id: str
    messages: list[dict] = field(default_factory=list)
    result: dict | None = None
    error: str | None = None


def _build_initial_content(item: BatchInput, sku_db: list[dict], jan_index: dict) -> list[dict]:
    if item.kind == "csv":
        csv_text = decode_csv_bytes(item.content)
        return [
            {
                "type": "text",
                "text": f"Here is a messy inventory CSV export. Extract every item.\n\n```csv\n{csv_text}\n```",
            }
        ]

    validate_image_bytes(item.content)
    media_type = _MEDIA_TYPES.get(item.image_suffix.lower(), "image/jpeg")
    image_data = base64.standard_b64encode(item.content).decode("utf-8")
    content = [
        {
            "type": "image",
            "source": {"type": "base64", "media_type": media_type, "data": image_data},
        },
        {
            "type": "text",
            "text": "Here is a photo of a handwritten inventory count sheet. Extract every item.",
        },
    ]
    decoded_codes = decode_barcodes(item.content)
    hint_block = _build_barcode_hint_content_block(decoded_codes, sku_db, jan_index)
    if hint_block is not None:
        content.append(hint_block)
    return content


def _submit_and_wait(requests: list[Request], poll_interval_seconds: float) -> dict[str, object]:
    """Submits one batch, polls to completion, returns {custom_id: result.result}."""
    batch = client.messages.batches.create(requests=requests)
    while True:
        batch = client.messages.batches.retrieve(batch.id)
        if batch.processing_status == "ended":
            break
        time.sleep(poll_interval_seconds)

    results = {}
    for result in client.messages.batches.results(batch.id):
        results[result.custom_id] = result.result
    return results


def _process_round_result(
    result: object,
    state: _ItemState,
    was_final_round: bool,
    sku_db: list[dict],
    search_index,
) -> tuple[str, _ItemState]:
    """Applies one item's batch result for the round it was just submitted
    in. Returns (destination, state), where destination is "tool", "final",
    or "done" -- the caller routes state into the correspondingly-named
    round dict. Mutates state.messages/.result/.error in place; never
    raises (a bad response becomes state.error, not an exception), so a
    problem with one item can never take down the rest of the batch."""
    if result.type != "succeeded":
        state.error = f"Batch request {result.type}"
        return "done", state

    response = result.message
    state.messages.append({"role": "assistant", "content": response.content})

    if response.stop_reason == "max_tokens":
        state.error = (
            "This input has too many items to process in one request "
            "(the response was cut off)."
        )
        return "done", state

    if was_final_round:
        text = next((b.text for b in response.content if b.type == "text"), None)
        if text is None:
            state.error = "Claude did not return a text response."
        else:
            try:
                state.result = json.loads(text)
            except json.JSONDecodeError:
                state.error = "Claude's response could not be parsed as JSON."
        return "done", state

    if response.stop_reason == "tool_use":
        tool_results = []
        for block in response.content:
            if block.type == "tool_use" and block.name == "lookup_sku":
                candidates = lookup_sku_candidates(
                    block.input["query"], sku_db, search_index=search_index
                )
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": json.dumps(candidates),
                    }
                )
        state.messages.append({"role": "user", "content": tool_results})
        return "tool", state

    state.messages.append(
        {
            "role": "user",
            "content": "Now output the final structured inventory JSON for everything you found.",
        }
    )
    return "final", state


def _force_final_phase(tool_phase: dict[str, _ItemState]) -> dict[str, _ItemState]:
    """Used past MAX_TOOL_ITERATIONS to move whatever's left in tool_phase
    straight to a final, tool-less structured-output call -- better a
    possibly-incomplete answer than a batch item stuck forever. Each of
    these items' last message is a tool_result turn (role "user") with no
    instruction attached; without one, the item would be submitted relying
    solely on output_config's format constraint to produce a complete final
    answer, with nothing telling the model it should stop and answer now.
    Appended as an extra content block on that SAME turn, not a new
    message: the Messages API requires tool_result blocks to come first in
    a turn and any text to come after, within one turn -- not as a second,
    separate user-role message with no assistant turn in between, which
    would violate strict role alternation."""
    for state in tool_phase.values():
        state.messages[-1]["content"] = state.messages[-1]["content"] + [
            {
                "type": "text",
                "text": "Now output the final structured inventory JSON for everything you found.",
            }
        ]
    return tool_phase


def _reconcile_round(
    tool_phase: dict[str, _ItemState],
    final_phase: dict[str, _ItemState],
    results: dict[str, object],
    sku_db: list[dict],
    search_index,
) -> tuple[dict[str, _ItemState], dict[str, _ItemState], dict[str, _ItemState]]:
    """Applies one round's batch results to whatever was just submitted
    (tool_phase and final_phase never share a custom_id, so merging them
    is safe). Returns (next_tool_phase, next_final_phase, newly_done) --
    the caller merges newly_done into its running done dict.

    Two things this guards against, since a submitted item and a result
    are matched purely by custom_id with no other cross-check: a
    custom_id that was submitted but is missing from the results (would
    otherwise silently vanish from the batch's final output with no
    explanation -- now finalized here as an explicit error instead), and
    a custom_id present in the results that was never submitted this
    round (an Anthropic-side inconsistency, not one this code caused --
    ignored rather than left to crash on a lookup against state that
    doesn't exist)."""
    submitted: dict[str, _ItemState] = {**tool_phase, **final_phase}
    next_tool_phase: dict[str, _ItemState] = {}
    next_final_phase: dict[str, _ItemState] = {}
    newly_done: dict[str, _ItemState] = {}

    for cid, result in results.items():
        state = submitted.pop(cid, None)
        if state is None:
            continue
        was_final_round = cid in final_phase
        destination, state = _process_round_result(
            result, state, was_final_round, sku_db, search_index
        )
        if destination == "tool":
            next_tool_phase[cid] = state
        elif destination == "final":
            next_final_phase[cid] = state
        else:
            newly_done[cid] = state

    # Anything still in `submitted` was sent but never came back with a
    # result.
    for cid, state in submitted.items():
        state.error = "No result returned for this item in the batch response."
        newly_done[cid] = state

    return next_tool_phase, next_final_phase, newly_done


def ingest_batch(
    inputs: list[BatchInput],
    sku_db_path: Path = SKU_DB_PATH,
    model: str = MODEL,
    poll_interval_seconds: float = 20.0,
) -> dict[str, dict]:
    """Runs a whole batch of store uploads through the extraction pipeline
    via the Batch API. Returns {custom_id: ingest-result-shaped dict} --
    the same shape ingest_csv/ingest_image return, so build_catalog and
    everything downstream works identically whether the result came from
    a live call or a batch. An item that failed (bad input, batch error)
    gets {"error": "..."} instead of an "items" key.

    Raises IngestError immediately (before submitting anything) if two
    inputs share a custom_id -- results are matched back to inputs purely
    by that ID, so a collision would otherwise silently overwrite one
    item's state with another's and drop it from the output with no error.
    """
    custom_ids = [item.custom_id for item in inputs]
    if len(custom_ids) != len(set(custom_ids)):
        duplicates = sorted({cid for cid in custom_ids if custom_ids.count(cid) > 1})
        raise IngestError(
            "Duplicate custom_id(s) in batch input: "
            f"{', '.join(duplicates)}. Each item must have a unique custom_id."
        )

    sku_db = json.loads(sku_db_path.read_text())["skus"]
    search_index = build_sku_search_index(sku_db)
    jan_index = build_jan_code_index(sku_db)

    tool_phase: dict[str, _ItemState] = {}
    final_phase: dict[str, _ItemState] = {}
    done: dict[str, _ItemState] = {}

    for item in inputs:
        state = _ItemState(custom_id=item.custom_id)
        try:
            content = _build_initial_content(item, sku_db, jan_index)
        except IngestError as exc:
            state.error = str(exc)
            done[item.custom_id] = state
            continue
        state.messages = [{"role": "user", "content": content}]
        tool_phase[item.custom_id] = state

    round_num = 0
    while tool_phase or final_phase:
        round_num += 1
        # Past the same iteration cap the live loop uses, stop asking for
        # more tool rounds and force whatever's left into the final round.
        if round_num > MAX_TOOL_ITERATIONS:
            final_phase.update(_force_final_phase(tool_phase))
            tool_phase = {}

        requests = []
        for cid, state in tool_phase.items():
            requests.append(
                Request(
                    custom_id=cid,
                    params=MessageCreateParamsNonStreaming(
                        model=model,
                        max_tokens=MAX_TOKENS,
                        system=SYSTEM_PROMPT,
                        tools=[LOOKUP_SKU_TOOL],
                        messages=state.messages,
                    ),
                )
            )
        for cid, state in final_phase.items():
            requests.append(
                Request(
                    custom_id=cid,
                    params=MessageCreateParamsNonStreaming(
                        model=model,
                        max_tokens=MAX_TOKENS,
                        system=SYSTEM_PROMPT,
                        output_config={"format": OUTPUT_SCHEMA},
                        messages=state.messages,
                    ),
                )
            )
        if not requests:
            break

        results = _submit_and_wait(requests, poll_interval_seconds)

        next_tool_phase, next_final_phase, newly_done = _reconcile_round(
            tool_phase, final_phase, results, sku_db, search_index
        )
        done.update(newly_done)
        tool_phase = next_tool_phase
        final_phase = next_final_phase

    output: dict[str, dict] = {}
    for cid, state in done.items():
        if state.error is not None:
            output[cid] = {"error": state.error}
            continue
        result = _apply_jan_code_overrides(state.result, sku_db, jan_index)
        result = _apply_expiration_status(result)
        output[cid] = result
    return output

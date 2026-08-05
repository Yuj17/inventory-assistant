"""Turn messy retailer inventory input (CSV or a photo of a count sheet) into
clean, structured inventory JSON, cross-checked against a mock SKU database."""

import base64
import io
import json
import sys
from datetime import date
from pathlib import Path

import anthropic
import zxingcpp
from dotenv import load_dotenv
from PIL import Image
from rapidfuzz import fuzz, process

load_dotenv()

MODEL = "claude-opus-5"
# ingest_csv's default: the eval suite found Sonnet matches Opus exactly on
# SKU matching and quantity (the two components with an objectively correct
# answer) at less than half the cost — the only real divergence is anomaly
# judgment on genuinely borderline counts (see README, case_08). So CSV
# ingestion defaults to Sonnet and escalates only the items it's actually
# unsure about (unmatched, or flagged anomalous) to MODEL (Opus) for a
# second look — see _escalate_borderline_items. This constant is CSV-only:
# ingest_image keeps defaulting to MODEL, since no accuracy comparison
# exists yet for the vision/handwriting path (see README's Known limitations).
MODEL_CSV_DEFAULT = "claude-sonnet-5"
SKU_DB_PATH = Path(__file__).parent / "sku_database.json"
# Generous enough for a few hundred line items' worth of structured JSON
# output; a large upload truncating mid-response is a real failure mode, not
# a hypothetical one — see MalformedResponseError's max_tokens check below.
MAX_TOKENS = 16000
# Safety net against a runaway tool-use loop (e.g. the model repeatedly
# calling lookup_sku without ever settling on a final answer). A normal
# ingestion — even a large one — resolves in a handful of turns, since every
# tool_use turn can carry many lookup_sku calls at once; this just bounds
# the worst case instead of looping (and burning tokens) forever.
MAX_TOOL_ITERATIONS = 20

# The SDK auto-retries 429 (rate limit), 5xx, and connection errors with
# jittered exponential backoff, honoring any Retry-After header. Default is 2
# attempts; bumped to 4 since ingestion is a background/async operation that
# can afford the extra latency in exchange for not failing on a transient
# blip. 4xx errors (bad request, auth) are never retried, by the SDK or us.
client = anthropic.Anthropic(max_retries=4)


class IngestError(Exception):
    """Base class for expected ingestion failures. The message is written to
    be shown directly in the UI — no stack trace, no internal details."""


class EmptyInputError(IngestError):
    pass


class UnsupportedEncodingError(IngestError):
    pass


class InvalidImageError(IngestError):
    pass


class ExtractionAPIError(IngestError):
    pass


class MalformedResponseError(IngestError):
    pass


class TruncatedResponseError(IngestError):
    pass


# Tried in order. cp932 (Windows-31J) covers the vast majority of "Japanese
# Excel exported this as Shift-JIS, not UTF-8" cases — a very real failure
# mode for a Japanese retailer's actual spreadsheet exports, not a
# hypothetical one.
CSV_ENCODING_CANDIDATES = ["utf-8-sig", "utf-8", "cp932", "euc-jp"]


def decode_csv_bytes(raw_bytes: bytes) -> str:
    """Decode uploaded CSV bytes to text, trying UTF-8 first and falling back
    through the encodings a Japanese retailer's own tools are likely to
    produce. Raises IngestError with a message safe to show to the user."""
    if not raw_bytes or not raw_bytes.strip():
        raise EmptyInputError("The uploaded file is empty.")

    for encoding in CSV_ENCODING_CANDIDATES:
        try:
            text = raw_bytes.decode(encoding)
            break
        except (UnicodeDecodeError, LookupError):
            continue
    else:
        raise UnsupportedEncodingError(
            "Could not read this file as text (tried UTF-8, Shift-JIS/CP932, EUC-JP). "
            "It may be corrupted, or not actually a CSV file."
        )

    if not text.strip():
        raise EmptyInputError("The uploaded file is empty.")
    return text


def validate_image_bytes(raw_bytes: bytes) -> None:
    """Pre-flight check that the bytes are actually a decodable image before
    spending an API call on them. Raises IngestError with a message safe to
    show to the user."""
    if not raw_bytes:
        raise EmptyInputError("The uploaded file is empty.")
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img.verify()
    except Exception as exc:
        raise InvalidImageError(
            "This file doesn't look like a valid image (PNG/JPEG/WEBP). It may be "
            "corrupted, or a different file type with an image extension."
        ) from exc


def load_sku_database(path: Path = SKU_DB_PATH) -> list[dict]:
    return json.loads(path.read_text())["skus"]


def build_sku_search_index(sku_db: list[dict]) -> dict[str, str]:
    """Maps a unique key per (SKU, name/alias variant) to that name text
    (lowercased), for fast fuzzy lookup via rapidfuzz. Build this once per
    ingestion and reuse it across every lookup_sku tool call (see
    _run_extraction) — at 10,000+ SKUs, rebuilding it on every call would
    dominate the cost, not the search itself.

    rapidfuzz.process.extract scores a mapping's *values* against the query
    and returns the matching *key* — so the name text (what we want scored)
    must be the value, not the key. Since several name/alias variants can
    map to the same SKU, and a dict key must be unique, the key encodes the
    SKU ID plus a variant index (e.g. "BEV-001::0"); split on "::" to
    recover the SKU ID from a match.
    """
    index: dict[str, str] = {}
    for sku in sku_db:
        names = [sku["name_en"], sku["name_ja"]] + sku.get("aliases", [])
        for i, name in enumerate(names):
            index[f"{sku['sku_id']}::{i}"] = name.lower()
    return index


def lookup_sku_candidates(
    query: str,
    sku_db: list[dict],
    limit: int = 3,
    search_index: dict[str, str] | None = None,
) -> list[dict]:
    """Fuzzy-match query against every SKU's name/alias variants.

    Uses rapidfuzz.process.extract — a C-accelerated batch search — instead
    of scoring one candidate at a time with difflib. Benchmarked in
    scale_test.py: ~4.7ms per call at 10,000 SKUs vs. ~421ms with the naive
    per-candidate difflib approach this replaced (about 90x faster; the
    naive approach added 15-20+ seconds of pure lookup latency to a
    50-item count sheet at that scale, though — importantly — it never
    cost extra API tokens, since the SKU database is never sent to Claude
    directly, only searched locally and returned as up to `limit`
    candidates regardless of database size).

    Pass a precomputed search_index (see build_sku_search_index) to avoid
    rebuilding it on every call within one ingestion.
    """
    query_norm = query.strip().lower()
    index = search_index if search_index is not None else build_sku_search_index(sku_db)
    sku_by_id = {sku["sku_id"]: sku for sku in sku_db}

    # Several name/alias variants can map to the same SKU, so the raw
    # top-N by name-match may contain duplicate SKUs — over-fetch, then
    # dedupe down to `limit` distinct SKUs by each one's best score.
    raw_matches = process.extract(query_norm, index, scorer=fuzz.ratio, limit=limit * 5)
    best_per_sku: dict[str, float] = {}
    for _matched_name, score, composite_key in raw_matches:
        sku_id = composite_key.rsplit("::", 1)[0]
        best_per_sku[sku_id] = max(score, best_per_sku.get(sku_id, 0))

    ranked = sorted(best_per_sku.items(), key=lambda kv: kv[1], reverse=True)
    return [
        {
            "sku_id": sku_id,
            "name_en": sku_by_id[sku_id]["name_en"],
            "name_ja": sku_by_id[sku_id]["name_ja"],
            "unit": sku_by_id[sku_id]["unit"],
            "typical_par": sku_by_id[sku_id]["typical_par"],
            "match_score": round(score / 100, 2),
        }
        for sku_id, score in ranked[:limit]
        if score / 100 > 0.3
    ]


LOOKUP_SKU_TOOL = {
    "name": "lookup_sku",
    "description": (
        "Look up candidate SKU matches in the retailer's inventory master data for a raw "
        "item name extracted from a count sheet or CSV. Returns the closest matches with "
        "each SKU's typical on-hand quantity (typical_par), which you should use to judge "
        "whether a counted quantity looks like a data error (e.g. a count far above "
        "typical_par is often a decimal or digit-transposition error)."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "The raw item name/description as it appeared in the source.",
            }
        },
        "required": ["query"],
    },
}


def build_jan_code_index(sku_db: list[dict]) -> dict[str, str]:
    """Maps jan_code -> sku_id for every SKU that has one. Unlike the fuzzy
    name index above, a JAN code is an exact identifier, not a string to
    score — a plain dict lookup is correct and sufficient here."""
    return {sku["jan_code"]: sku["sku_id"] for sku in sku_db if sku.get("jan_code")}


def lookup_sku_by_jan_code(
    jan_code: str,
    sku_db: list[dict],
    jan_index: dict[str, str] | None = None,
) -> dict | None:
    """Exact-match SKU lookup by JAN/barcode. Returns the full SKU record
    (not a candidate-shaped dict with a match_score) since this is never
    exposed to Claude as a tool — its callers just need the real record."""
    index = jan_index if jan_index is not None else build_jan_code_index(sku_db)
    sku_id = index.get(jan_code)
    if sku_id is None:
        return None
    return next((sku for sku in sku_db if sku["sku_id"] == sku_id), None)


def decode_barcodes(image_bytes: bytes) -> list[str]:
    """Decode any EAN-13 (JAN code) barcodes present in an image, using
    zxing-cpp — deterministic, local, zero API cost. Filtered to EAN-13
    only: a shelf photo can plausibly contain an unrelated QR code (a
    coupon, a POP ad), which should never be treated as a product
    identifier. This is an enhancement, not a requirement — any decode
    failure degrades to "no barcodes found" rather than raising, since a
    corrupt or unusual image should still fall through to the normal
    vision + fuzzy-match path."""
    try:
        image = Image.open(io.BytesIO(image_bytes))
        results = zxingcpp.read_barcodes(image, formats=zxingcpp.BarcodeFormat.EAN13)
        return [r.text for r in results if r.valid]
    except Exception:
        return []


def _build_barcode_hint_content_block(
    decoded_codes: list[str],
    sku_db: list[dict],
    jan_index: dict[str, str],
) -> dict | None:
    """If any decoded barcodes resolve to a known SKU, tell Claude what was
    found so it can copy the value into the right line item's jan_code
    rather than trying to OCR small barcode-adjacent digits itself."""
    if not decoded_codes:
        return None
    lines = []
    for code in decoded_codes:
        sku = lookup_sku_by_jan_code(code, sku_db, jan_index)
        if sku:
            lines.append(f"{code} -> SKU {sku['sku_id']} ({sku['name_en']})")
        else:
            lines.append(f"{code} -> no matching SKU in the master data")
    return {
        "type": "text",
        "text": (
            "Barcode(s) detected in this image via local image processing:\n"
            + "\n".join(lines)
            + "\n\nIf a barcode belongs to a line item visible in the photo, set that "
            "item's jan_code to the exact value shown above — do not try to read the "
            "barcode digits yourself."
        ),
    }


def _apply_jan_code_overrides(
    result: dict,
    sku_db: list[dict],
    jan_index: dict[str, str],
) -> dict:
    """A JAN code is an exact identifier; if an item has one and it resolves
    to a known SKU, that's more trustworthy than the fuzzy name match Claude
    made via the lookup_sku tool, so it wins. v1 scope: override silently —
    no separate mismatch-flagging field, since anomaly/anomaly_reason are
    specifically about quantity looking like a data-entry error, not about
    a barcode disagreeing with a name match."""
    for item in result.get("items", []):
        jan_code = item.get("jan_code")
        if not jan_code:
            continue
        sku = lookup_sku_by_jan_code(jan_code, sku_db, jan_index)
        if sku:
            item["matched_sku_id"] = sku["sku_id"]
    return result


def _apply_expiration_status(result: dict, reference_date: date | None = None) -> dict:
    """Whether an extracted expiration_date is actually in the past is a
    plain date comparison, not something Claude should judge — same
    philosophy as the JAN-code override above. Sets item["expired"] to
    True/False when expiration_date parses cleanly, or None when it's
    missing or unparseable (unknown/not-applicable, and must never trigger
    a hold — only an explicit True should)."""
    ref = reference_date if reference_date is not None else date.today()
    for item in result.get("items", []):
        expiration_date = item.get("expiration_date")
        if not expiration_date:
            item["expired"] = None
            continue
        try:
            parsed = date.fromisoformat(expiration_date)
        except (ValueError, TypeError):
            item["expired"] = None
            continue
        item["expired"] = parsed < ref
    return result


def _is_borderline(item: dict) -> bool:
    """A first-pass extraction worth a second, costlier look: either no SKU
    match was found at all, or the model itself flagged the count as a
    possible data-entry error. Both are genuine judgment calls (not typos)
    and, per the README's Opus/Sonnet comparison, anomaly detection is
    specifically where the two models diverge — SKU matching and quantity
    extraction are identical between them."""
    return bool(item.get("anomaly")) or item.get("matched_sku_id") is None


def _borderline_indices(items: list[dict]) -> list[int]:
    return [i for i, item in enumerate(items) if _is_borderline(item)]


def _splice_escalated_items(
    items: list[dict], indices: list[int], escalated_items: list[dict]
) -> list[dict]:
    """Replace items[i] for each i in indices with the corresponding
    escalated re-extraction, matched back by position within the borderline
    subset (stable, since that subset is built from and fed to the
    escalation call in the same fixed order — see _escalate_borderline_items'
    numbered-row prompt, which explicitly asks for one item per row in the
    same order). If the escalated count doesn't match the borderline count,
    positional correspondence can no longer be trusted (the model merged,
    split, or dropped a row) — rather than risk silently attaching one
    row's data to a different row, every borderline item is left as its
    original (pre-escalation) read in that case. A re-extraction fed only
    the borderline rows in isolation can lose store_id context the full
    sheet had — carried forward from the original item when the escalated
    read came back null."""
    if len(escalated_items) != len(indices):
        return items
    for position, original_index in enumerate(indices):
        replacement = escalated_items[position]
        if replacement.get("store_id") is None and items[original_index].get("store_id") is not None:
            replacement["store_id"] = items[original_index]["store_id"]
        items[original_index] = replacement
    return items


def _escalate_borderline_items(
    result: dict,
    sku_db: list[dict],
    escalation_model: str = MODEL,
    usage_log: list | None = None,
) -> dict:
    """Re-run just the borderline items (see _is_borderline) through a
    stronger model and splice the improved reads back in, so a large upload
    with a handful of genuinely ambiguous rows doesn't pay full
    escalated-model rates on every unambiguous one too. Rows are numbered
    in the prompt and the model is told explicitly to preserve a strict
    one-item-per-row correspondence — _splice_escalated_items relies on
    that positional correspondence to know which item each escalated read
    belongs to, and refuses to splice at all if the returned count doesn't
    match (see its docstring)."""
    items = result.get("items", [])
    indices = _borderline_indices(items)
    if not indices:
        return result

    borderline_rows = "\n".join(f"[{position + 1}] {items[i]['raw_text']}" for position, i in enumerate(indices))
    user_content = [
        {
            "type": "text",
            "text": (
                f"A first pass flagged these {len(indices)} rows as either unmatched or a "
                "possibly anomalous count. Re-examine each one carefully and extract it "
                "fresh — do not assume the first pass was right. The rows below are "
                f"numbered [1] through [{len(indices)}]; return exactly one item per row, "
                "in that same order — never merge two numbered rows into a single item, "
                "and never split one numbered row into more than one item.\n\n```\n"
                + borderline_rows + "\n```"
            ),
        }
    ]
    escalated = _run_extraction(user_content, sku_db, model=escalation_model, usage_log=usage_log)
    result["items"] = _splice_escalated_items(items, indices, escalated.get("items", []))
    return result


OUTPUT_SCHEMA = {
    "type": "json_schema",
    "schema": {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "raw_text": {"type": "string"},
                        "matched_sku_id": {"type": ["string", "null"]},
                        "item_name": {"type": "string"},
                        "quantity": {"type": "number"},
                        "unit": {"type": "string"},
                        "anomaly": {"type": "boolean"},
                        "anomaly_reason": {"type": ["string", "null"]},
                        "store_id": {"type": ["string", "null"]},
                        "jan_code": {"type": ["string", "null"]},
                        "expiration_date": {"type": ["string", "null"]},
                    },
                    "required": [
                        "raw_text",
                        "matched_sku_id",
                        "item_name",
                        "quantity",
                        "unit",
                        "anomaly",
                        "anomaly_reason",
                        "store_id",
                        "jan_code",
                        "expiration_date",
                    ],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["items"],
        "additionalProperties": False,
    },
}

SYSTEM_PROMPT = """You are an inventory data ingestion assistant for a Japanese retailer. \
You receive messy, real-world inventory input — either an inconsistent CSV/spreadsheet \
export or a photo of a handwritten count sheet — and turn it into clean, standardized \
inventory records.

For every line item you find:
1. Extract the item description, the counted quantity, and the unit (infer the unit if not \
stated, e.g. "12" next to rice crackers means 12 packs).
2. Call the lookup_sku tool with the raw item text to find the closest match in the \
retailer's SKU master and its typical on-hand quantity (typical_par).
3. Decide whether the counted quantity is anomalous relative to typical_par. Flag it if it's \
wildly outside a plausible range for that SKU (e.g. 40 counted where typical_par is 8 — \
likely a transposed digit or decimal slip), not just "high" or "low" by a normal margin.
4. If no reasonable SKU match exists, set matched_sku_id to null and item_name to your best \
cleaned-up label — still include the item in the output.
5. Check whether the input identifies which store/location each row belongs to — a "store", \
"location", or "branch" column, a store name/code prefixed on each row, or distinct labeled \
sections for different locations (this is common when a chain sends one consolidated sheet \
covering all its stores instead of one sheet per store). If you find one, set store_id to \
that store's identifier exactly as written for every item belonging to it. If the whole \
input is clearly for a single store with no such identifier anywhere, set store_id to null \
for every item — do not invent one.
6. Check whether a JAN code / barcode number is available for a line item — a barcode/JAN/UPC \
column in a CSV, digits printed near a barcode in a photo, or a value already resolved for \
you in a "Barcode(s) detected" note earlier in this conversation (if present, prefer that \
value exactly rather than trying to read barcode digits yourself). If one is available, set \
jan_code to that value verbatim. Never invent a jan_code — if none is genuinely present, set \
it to null.
7. Check whether a best-by, use-by, or expiration date is available for a line item — printed \
on packaging in a photo, or present in a CSV column. Normalize it to YYYY-MM-DD format \
regardless of how it's written in the source (e.g. "2026年8月10日" or "26.8.10" both become \
"2026-08-10"). Never invent an expiration_date — if none is genuinely present, set it to null.

Return every line item you can identify, even ones you're unsure about."""


def _call_messages_api(**kwargs):
    """client.messages.create(), with Anthropic's typed exceptions translated
    into IngestError messages safe to show directly in the UI."""
    try:
        return client.messages.create(**kwargs)
    except anthropic.AuthenticationError as exc:
        raise ExtractionAPIError(
            "Authentication with the Claude API failed — check that ANTHROPIC_API_KEY "
            "in your .env file is set and valid."
        ) from exc
    except anthropic.RateLimitError as exc:
        raise ExtractionAPIError(
            "Rate limited by the Claude API. Wait a moment and try again."
        ) from exc
    except anthropic.BadRequestError as exc:
        raise ExtractionAPIError(
            f"The Claude API rejected this request: {exc.message}"
        ) from exc
    except anthropic.APIStatusError as exc:
        raise ExtractionAPIError(
            f"The Claude API returned an error (status {exc.status_code}). Try again "
            "in a moment."
        ) from exc
    except anthropic.APIConnectionError as exc:
        raise ExtractionAPIError(
            "Could not reach the Claude API — check your internet connection and try again."
        ) from exc


def _run_extraction(
    user_content: list[dict],
    sku_db: list[dict],
    model: str = MODEL,
    usage_log: list | None = None,
) -> dict:
    """usage_log, if given, gets each API response's .usage appended — purely
    for external cost/latency instrumentation (see eval.py's model comparison);
    the returned structured JSON is unaffected either way."""
    messages = [{"role": "user", "content": user_content}]
    # Built once per ingestion, reused for every lookup_sku call below —
    # see build_sku_search_index's docstring for why that matters at scale.
    search_index = build_sku_search_index(sku_db)

    iterations = 0
    while True:
        iterations += 1
        if iterations > MAX_TOOL_ITERATIONS:
            raise ExtractionAPIError(
                "This input is causing the extraction to loop without finishing. "
                "Try again, or split the input into smaller batches."
            )
        response = _call_messages_api(
            model=model,
            max_tokens=MAX_TOKENS,
            system=SYSTEM_PROMPT,
            tools=[LOOKUP_SKU_TOOL],
            messages=messages,
        )
        if usage_log is not None:
            usage_log.append(response.usage)
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason == "max_tokens":
            raise TruncatedResponseError(
                "This input has too many items to process in one request (the "
                "response was cut off). Try splitting it into smaller batches."
            )

        if response.stop_reason != "tool_use":
            break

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
        messages.append({"role": "user", "content": tool_results})

    messages.append(
        {
            "role": "user",
            "content": "Now output the final structured inventory JSON for everything you found.",
        }
    )
    final = _call_messages_api(
        model=model,
        max_tokens=MAX_TOKENS,
        system=SYSTEM_PROMPT,
        output_config={"format": OUTPUT_SCHEMA},
        messages=messages,
    )
    if usage_log is not None:
        usage_log.append(final.usage)
    if final.stop_reason == "max_tokens":
        raise TruncatedResponseError(
            "This input has too many items to process in one request (the "
            "response was cut off). Try splitting it into smaller batches."
        )
    text = next((b.text for b in final.content if b.type == "text"), None)
    if text is None:
        raise MalformedResponseError("Claude did not return a text response. Try again.")
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise MalformedResponseError(
            "Claude's response could not be parsed as JSON. This is unexpected — try again."
        ) from exc
    parsed = _apply_jan_code_overrides(parsed, sku_db, build_jan_code_index(sku_db))
    return _apply_expiration_status(parsed)


def ingest_csv(
    csv_text: str,
    sku_db_path: Path = SKU_DB_PATH,
    model: str = MODEL_CSV_DEFAULT,
    escalate: bool = True,
    escalation_model: str = MODEL,
    usage_log: list | None = None,
) -> dict:
    """escalate (on by default) re-runs any borderline items — unmatched, or
    flagged anomalous — through escalation_model for a second look; see
    _escalate_borderline_items. Pass escalate=False for a pure single-model
    run (e.g. the eval suite, which measures one model's raw accuracy)."""
    if not csv_text or not csv_text.strip():
        raise EmptyInputError("The uploaded file is empty.")
    sku_db = load_sku_database(sku_db_path)
    user_content = [
        {
            "type": "text",
            "text": f"Here is a messy inventory CSV export. Extract every item.\n\n```csv\n{csv_text}\n```",
        }
    ]
    result = _run_extraction(user_content, sku_db, model=model, usage_log=usage_log)
    if escalate and model != escalation_model:
        result = _escalate_borderline_items(result, sku_db, escalation_model, usage_log=usage_log)
    return result


def ingest_csv_bytes(
    raw_bytes: bytes,
    sku_db_path: Path = SKU_DB_PATH,
    model: str = MODEL_CSV_DEFAULT,
    escalate: bool = True,
    escalation_model: str = MODEL,
) -> dict:
    """Like ingest_csv, but takes raw uploaded bytes and auto-detects the
    text encoding (handles the common case of a Japanese Excel export saved
    as Shift-JIS/CP932 instead of UTF-8)."""
    csv_text = decode_csv_bytes(raw_bytes)
    return ingest_csv(csv_text, sku_db_path, model=model, escalate=escalate, escalation_model=escalation_model)


def ingest_image(image_path: str, sku_db_path: Path = SKU_DB_PATH, model: str = MODEL) -> dict:
    sku_db = load_sku_database(sku_db_path)
    path = Path(image_path)
    raw_bytes = path.read_bytes()
    validate_image_bytes(raw_bytes)
    media_type = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    }.get(path.suffix.lower(), "image/jpeg")
    image_data = base64.standard_b64encode(raw_bytes).decode("utf-8")
    user_content = [
        {
            "type": "image",
            "source": {"type": "base64", "media_type": media_type, "data": image_data},
        },
        {
            "type": "text",
            "text": "Here is a photo of a handwritten inventory count sheet. Extract every item.",
        },
    ]
    decoded_codes = decode_barcodes(raw_bytes)
    hint_block = _build_barcode_hint_content_block(
        decoded_codes, sku_db, build_jan_code_index(sku_db)
    )
    if hint_block is not None:
        user_content.append(hint_block)
    return _run_extraction(user_content, sku_db, model=model)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Usage: python ingest.py <path-to-csv-or-image>")
        sys.exit(1)

    input_path = Path(sys.argv[1])
    try:
        if input_path.suffix.lower() == ".csv":
            result = ingest_csv_bytes(input_path.read_bytes())
        else:
            result = ingest_image(str(input_path))
    except IngestError as exc:
        print(f"Error: {exc}")
        sys.exit(1)

    print(json.dumps(result, indent=2, ensure_ascii=False))

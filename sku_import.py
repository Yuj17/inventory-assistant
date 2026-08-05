"""Let a retailer populate the SKU catalog from whatever rough product list
they already have — a spreadsheet export with inconsistent columns, partial
pricing, English-only or Japanese-only names — instead of hand-editing
sku_database.json. Same underlying idea as ingest.py: don't require clean
structured data to exist before the tool is useful.

Claude fills in whatever's missing (translation, category, par levels,
descriptions, aliases) and flags anything it had to guess at. SKU IDs are
assigned deterministically in code, not by the model, so imports are
collision-safe and reproducible.
"""

import json
import re
from pathlib import Path
from typing import Optional

from ingest import IngestError, EmptyInputError, MAX_TOKENS, MODEL, _call_messages_api

SKU_DB_PATH = Path(__file__).parent / "sku_database.json"


def _known_categories(sku_db_path: Path = SKU_DB_PATH) -> list[str]:
    """Derived from the live database rather than a hardcoded list, so this
    can't silently drift out of sync as categories get added over time (it
    already had — sku_database.json has grown to 10 categories since this
    was first written with 7)."""
    data = json.loads(sku_db_path.read_text())
    return sorted({sku["category"] for sku in data["skus"]})


IMPORT_SCHEMA = {
    "type": "json_schema",
    "schema": {
        "type": "object",
        "properties": {
            "skus": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name_en": {"type": "string"},
                        "name_ja": {"type": "string"},
                        "aliases": {"type": "array", "items": {"type": "string"}},
                        "category": {"type": "string"},
                        "unit": {"type": "string"},
                        "typical_par": {"type": "integer"},
                        "low_stock_threshold": {"type": "integer"},
                        "unit_cost_jpy": {"type": "number"},
                        "retail_price_jpy": {"type": "number"},
                        "description_en": {"type": "string"},
                        "description_ja": {"type": "string"},
                        "jan_code": {"type": ["string", "null"]},
                        "raw_source_row": {"type": "string"},
                        "fields_estimated": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Which fields above were guessed rather than taken from the source row.",
                        },
                    },
                    "required": [
                        "name_en", "name_ja", "aliases", "category", "unit",
                        "typical_par", "low_stock_threshold", "unit_cost_jpy",
                        "retail_price_jpy", "description_en", "description_ja",
                        "jan_code", "raw_source_row", "fields_estimated",
                    ],
                    "additionalProperties": False,
                },
            },
            "warnings": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["skus", "warnings"],
        "additionalProperties": False,
    },
}

SYSTEM_PROMPT = """You are helping a Japanese retailer onboard their product list into a \
structured, bilingual SKU catalog. You will receive a rough product list exactly as the \
retailer already has it — inconsistent columns, English-only or Japanese-only names, \
missing prices, missing categories. Your job is to turn each row into a complete catalog \
entry, filling in whatever's missing with a reasonable estimate rather than rejecting the \
row.

For every product row:
1. name_en / name_ja: provide both. Translate if only one language was given — use a \
natural retail product name, not a literal word-for-word translation.
2. aliases: 3-5 short strings a store clerk might actually write on a handwritten count \
sheet or in a spreadsheet cell for this item (abbreviations, common shorthand, partial \
names, in English and/or Japanese as appropriate).
3. category: use one of these existing categories if it clearly fits: {categories}. \
Only invent a new category (lowercase, one or two words) if none of those fit.
4. unit: the natural counting unit for this product (bottle, can, bag, box, piece, kg, etc).
5. typical_par: a plausible normal on-hand quantity for a small-to-mid-size retailer, \
given the product type — use the source row's count/par if it gives one.
6. low_stock_threshold: roughly 15% of typical_par, minimum 2, unless the source specifies \
its own reorder point.
7. unit_cost_jpy / retail_price_jpy: use given prices if present; otherwise estimate a \
plausible Japanese retail price for this product type, with unit_cost_jpy around 60-70% \
of retail_price_jpy.
8. description_en / description_ja: one short marketing-style sentence each.
9. jan_code: UNLIKE every other field above, do NOT estimate this one. Only fill it in if a \
JAN code, barcode number, or UPC is literally present in the source row for this product \
(a barcode/JAN/UPC column, or digits clearly labeled as such). A fabricated-but-real-looking \
barcode is actively misleading in a way a guessed price isn't — if none is present, set it \
to null, always.
10. raw_source_row: echo back the original row text you were working from.
11. fields_estimated: list which of the fields above you had to guess rather than read \
directly from the source (e.g. ["retail_price_jpy", "typical_par"]). Empty list if the \
source row gave you everything.

Process every row in the input, even ones with very little information. Use the warnings \
list to flag anything genuinely ambiguous (e.g. a row that might be a duplicate of another, \
or text that doesn't look like a product at all)."""


def import_sku_catalog(
    source_text: str, model: str = MODEL, sku_db_path: Path = SKU_DB_PATH
) -> dict:
    """Turn a rough product list into complete SKU catalog entries (without
    sku_id — that's assigned deterministically by merge_into_database)."""
    if not source_text or not source_text.strip():
        raise EmptyInputError("The product list is empty.")

    system_prompt = SYSTEM_PROMPT.format(categories=", ".join(_known_categories(sku_db_path)))
    response = _call_messages_api(
        model=model,
        max_tokens=MAX_TOKENS,
        system=system_prompt,
        output_config={"format": IMPORT_SCHEMA},
        messages=[
            {
                "role": "user",
                "content": (
                    "Here is the retailer's raw product list. Produce a complete catalog "
                    f"entry for every row.\n\n```\n{source_text}\n```"
                ),
            }
        ],
    )
    if response.stop_reason == "max_tokens":
        raise IngestError(
            "This product list has too many rows to process in one request. "
            "Try splitting it into smaller batches."
        )
    text = next((b.text for b in response.content if b.type == "text"), None)
    if text is None:
        raise IngestError("Claude did not return a text response. Try again.")
    return json.loads(text)


def _slugify_prefix(category: str) -> str:
    letters = re.sub(r"[^A-Za-z]", "", category.upper())
    return (letters[:3] or "SKU").ljust(3, "X")


def _next_id(prefix: str, existing_ids: set[str]) -> str:
    n = 1
    while f"{prefix}-{n:03d}" in existing_ids:
        n += 1
    return f"{prefix}-{n:03d}"


def assign_sku_ids(new_skus: list[dict], existing_sku_db: list[dict]) -> list[dict]:
    """Deterministic, collision-safe ID assignment — never left to the model.
    One prefix per category, reusing an existing category's prefix if the
    category name matches an existing SKU's category."""
    existing_ids = {s["sku_id"] for s in existing_sku_db}
    category_prefix: dict[str, str] = {}
    for sku in existing_sku_db:
        prefix = sku["sku_id"].rsplit("-", 1)[0]
        category_prefix.setdefault(sku["category"], prefix)

    assigned = []
    for sku in new_skus:
        category = sku["category"]
        if category not in category_prefix:
            prefix = _slugify_prefix(category)
            # avoid colliding with another category's prefix
            existing_prefixes = set(category_prefix.values())
            suffix = 0
            candidate = prefix
            while candidate in existing_prefixes:
                suffix += 1
                candidate = f"{prefix[:2]}{suffix}"
            category_prefix[category] = candidate
        prefix = category_prefix[category]
        sku_id = _next_id(prefix, existing_ids)
        existing_ids.add(sku_id)
        assigned.append({"sku_id": sku_id, **sku})
    return assigned


def merge_into_database(
    new_skus: list[dict],
    sku_db_path: Path = SKU_DB_PATH,
    dry_run: bool = False,
) -> list[dict]:
    """Assign IDs to new_skus (from import_sku_catalog's "skus" list, minus
    the raw_source_row/fields_estimated scratch fields) and append them to
    sku_database.json. Returns the full, updated SKU list."""
    data = json.loads(sku_db_path.read_text())
    clean_new_skus = [
        {k: v for k, v in sku.items() if k not in ("raw_source_row", "fields_estimated")}
        for sku in new_skus
    ]
    with_ids = assign_sku_ids(clean_new_skus, data["skus"])
    data["skus"].extend(with_ids)

    if not dry_run:
        sku_db_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")

    return data["skus"]


if __name__ == "__main__":
    import sys

    if len(sys.argv) != 2:
        print("Usage: python sku_import.py <path-to-product-list.csv>")
        sys.exit(1)

    source_path = Path(sys.argv[1])
    try:
        result = import_sku_catalog(source_path.read_text())
    except IngestError as exc:
        print(f"Error: {exc}")
        sys.exit(1)

    print(f"Parsed {len(result['skus'])} products.")
    for w in result.get("warnings", []):
        print(f"WARNING: {w}")

    updated = merge_into_database(result["skus"])
    print(f"sku_database.json now has {len(updated)} SKUs.")

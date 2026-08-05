"""Turn ingest.py's structured inventory JSON into catalog feeds for downstream
sales channels (ecommerce, delivery marketplaces) — a normalized internal
schema plus per-platform adapters, so adding a new channel means adding one
adapter function, not re-touching the ingestion pipeline.

Every catalog item carries both English and Japanese name/description, and
each adapter takes a `locale` so the same extraction can publish an English
storefront and a Japanese one (e.g. DoorDash Japan) without re-running
ingestion.

No live API calls are made here: these functions produce the payloads a
retailer (or their engineer) would upload/POST, grounded in each platform's
real schema.

Two export modes, matching two different real operational patterns:
  - "full_catalog": name/description/price/category — set up once, changed
    rarely. Shopify product CSV import format and DoorDash Menu Push.
      https://help.shopify.com/en/manual/products/import-export/using-csv
      https://developer.doordash.com/en-US/docs/marketplace/how_to/menu_push/
  - "stock_update": just availability — the thing that actually changes
    daily. Shopify's dedicated Inventory CSV and DoorDash's item-availability
    ("86ing") endpoint, both intentionally lighter than a full catalog push.
      https://help.shopify.com/en/manual/products/inventory/setup/inventory-csv
      https://developer.doordash.com/en-US/docs/marketplace/how_to/item_status/
"""

import csv
import io
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

from ingest import SKU_DB_PATH, load_sku_database

Locale = Literal["en", "ja"]

CATEGORY_LABELS: dict[str, dict[Locale, str]] = {
    "beverages": {"en": "Beverages", "ja": "飲料"},
    "snacks": {"en": "Snacks", "ja": "スナック"},
    "grocery": {"en": "Grocery", "ja": "食料品"},
    "deli": {"en": "Deli", "ja": "惣菜"},
    "household": {"en": "Household", "ja": "日用品"},
    "frozen": {"en": "Frozen", "ja": "冷凍食品"},
    "dairy": {"en": "Dairy", "ja": "乳製品"},
    "health": {"en": "Health", "ja": "健康"},
    "stationery": {"en": "Stationery", "ja": "文房具"},
    "pet": {"en": "Pet Supplies", "ja": "ペット用品"},
}


def _to_minor_units(amount: float) -> int:
    """JPY has no minor unit ("cents") — the platform amount is the plain
    yen integer, not amount * 100. This project is JPY-only throughout
    (see price_jpy on every catalog item), so this doesn't need to branch
    on currency."""
    return int(round(amount))


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "item"


def _category_label(category: str, locale: Locale) -> str:
    return CATEGORY_LABELS.get(category, {}).get(locale, category.title())


def split_items_by_store(ingest_result: dict, default_store_id: str) -> dict[str, dict]:
    """Split one ingest.py result into one result per store, for the common
    real-world case where a chain sends a single consolidated sheet covering
    every location instead of one file per store. ingest.py tags each item
    with store_id when it can find one in the source (a store/location
    column, a per-row prefix, labeled sections); items with no store_id
    (store_id is null, or the whole sheet is genuinely single-store) fall
    back to default_store_id — normally the uploaded filename — so nothing
    is silently dropped.

    Returns {store_id: {"items": [...]}, ...}, i.e. a dict of ingest-result-
    shaped dicts, one per store, ready to feed into build_catalog /
    export_catalog exactly like a single-store result would be.
    """
    by_store: dict[str, list[dict]] = {}
    for item in ingest_result.get("items", []):
        store_id = item.get("store_id") or default_store_id
        by_store.setdefault(store_id, []).append(item)
    return {store_id: {"items": items} for store_id, items in by_store.items()}


def build_catalog(
    ingest_result: dict,
    sku_db: Optional[list[dict]] = None,
    default_low_stock_threshold: int = 1,
    override_threshold: Optional[int] = None,
) -> dict:
    """Split extracted inventory items into three buckets before anything
    reaches a revenue-generating channel:

    - catalog_items: matched to a known SKU, count looks sane -> safe to publish
      (each one carries an "active" availability status — see below)
    - held_for_review: matched to a known SKU but held back for one or more
      reasons (see hold_reasons on each item): "anomaly" (the count was
      flagged by ingest.py) and/or "expired" (its expiration_date has
      passed, per ingest.py's deterministic date check) -> price/description
      are known, but we do NOT trust this item enough to publish live
      availability from it
    - unmapped_items: no SKU match at all -> needs a human to create the
      catalog entry before this item can be sold anywhere

    Held-back items are deliberately excluded from live availability: pushing
    "400 in stock" to DoorDash when the real count is likely 4 causes
    overselling and cancelled orders; selling stock that's already past its
    use-by date is worse. Flag it, don't ship it downstream.

    Every item (in every bucket) carries item_index -- its position in the
    original ingest_result["items"], not in whichever bucket it lands in.
    held_for_review's bucket-position is NOT a safe identifier on its own:
    a later action (e.g. onboarding a new SKU for a previously-unmapped
    item) can change which items are held and in what order on a rebuild,
    silently shifting bucket-positions. item_index is what stays stable
    across rebuilds of the same underlying ingest_result, and is what the
    resolution audit trail (history.py) keys against.

    Availability threshold: a catalog item's "active" status is
    quantity_available >= threshold, where threshold is (in priority order)
    override_threshold if given, else the SKU's own "low_stock_threshold"
    from sku_database.json, else default_low_stock_threshold. A threshold is
    always clamped to >= 1, so zero on-hand is never "available" regardless
    of configuration. Below-threshold items stay IN catalog_items (they're
    still a real, trustworthy product) with active=False, so the platform
    shows them as sold out rather than dropping the listing entirely.

    Each catalog item carries both name_en/name_ja and description_en/
    description_ja so a single extraction can drive an English or Japanese
    storefront.
    """
    sku_db = sku_db if sku_db is not None else load_sku_database()
    sku_by_id = {s["sku_id"]: s for s in sku_db}

    catalog_items, held_for_review, unmapped_items = [], [], []

    for item_index, item in enumerate(ingest_result.get("items", [])):
        sku = sku_by_id.get(item.get("matched_sku_id"))
        if sku is None:
            unmapped_items.append(
                {
                    "item_index": item_index,
                    "raw_text": item.get("raw_text"),
                    "item_name": item.get("item_name"),
                    "quantity": item.get("quantity"),
                    "unit": item.get("unit"),
                    "reason": "No SKU match — needs manual catalog entry before it can be sold.",
                }
            )
            continue

        quantity = item.get("quantity", 0)
        threshold = override_threshold
        if threshold is None:
            threshold = sku.get("low_stock_threshold")
        if threshold is None:
            threshold = default_low_stock_threshold
        threshold = max(1, threshold)

        catalog_item = {
            "item_index": item_index,
            "sku_id": sku["sku_id"],
            "name_en": sku["name_en"],
            "name_ja": sku["name_ja"],
            "description_en": sku["description_en"],
            "description_ja": sku["description_ja"],
            "category": sku["category"],
            "unit": sku["unit"],
            "price_jpy": sku["retail_price_jpy"],
            "currency": "JPY",
            "jan_code": sku.get("jan_code"),
            "expiration_date": item.get("expiration_date"),
            "quantity_available": quantity,
            "low_stock_threshold": threshold,
            "active": quantity >= threshold,
        }

        # An item can be held for more than one reason at once (e.g. an
        # anomalous count on something that's also past its date) — collect
        # every reason that applies rather than picking just one.
        hold_reasons = []
        if item.get("anomaly"):
            hold_reasons.append("anomaly")
            catalog_item["anomaly_reason"] = item.get("anomaly_reason")
        if item.get("expired") is True:
            hold_reasons.append("expired")

        if hold_reasons:
            catalog_item["hold_reasons"] = hold_reasons
            held_for_review.append(catalog_item)
        else:
            catalog_items.append(catalog_item)

    return {
        "catalog_items": catalog_items,
        "held_for_review": held_for_review,
        "unmapped_items": unmapped_items,
    }


def to_shopify_csv(catalog_items: list[dict], vendor: str = "Retailer", locale: Locale = "en") -> str:
    """Shopify product CSV import format. Column names match Shopify's
    current importer (help.shopify.com/en/manual/products/import-export/using-csv):
    Title is the only strictly required column; URL handle is required when
    the file will be re-imported to update existing products.
    """
    fieldnames = [
        "Title",
        "URL handle",
        "Description",
        "Vendor",
        "Product category",
        "Type",
        "Tags",
        "Status",
        "Price",
        "SKU",
        "Barcode",
        "Inventory quantity",
        "Published on online store",
    ]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()

    for item in catalog_items:
        name = item[f"name_{locale}"]
        category_label = _category_label(item["category"], locale)
        writer.writerow(
            {
                "Title": name,
                # The handle is a URL slug, always ASCII regardless of locale,
                # so both language exports resolve to the same product.
                "URL handle": f"{_slugify(item['name_en'])}-{item['sku_id'].lower()}",
                "Description": item[f"description_{locale}"],
                "Vendor": vendor,
                "Product category": category_label,
                "Type": category_label,
                "Tags": category_label,
                "Status": "active" if item["active"] else "draft",
                "Price": item["price_jpy"],
                "SKU": item["sku_id"],
                "Barcode": item.get("jan_code") or "",
                "Inventory quantity": item["quantity_available"],
                "Published on online store": "TRUE" if item["active"] else "FALSE",
            }
        )

    return buf.getvalue()


def to_doordash_menu(
    catalog_items: list[dict],
    store_merchant_id: str,
    store_name: str,
    locale: Locale = "en",
    open_hours: Optional[list[dict]] = None,
) -> tuple[dict, list[str]]:
    """DoorDash Marketplace Menu Push request format
    (developer.doordash.com/en-US/docs/marketplace/how_to/menu_push/):
    top-level reference/store/open_hours/special_hours/menu, with menu ->
    categories[] -> items[]. Prices are in the currency's minor unit — for
    JPY (zero-decimal) that's just the yen amount.

    open_hours/special_hours are real, required fields DoorDash uses to
    decide when the store is orderable — we don't have real store hours, so
    unless the caller supplies them this returns an explicit placeholder and
    a warning. Do not submit the placeholder as-is.
    """
    warnings = []
    if open_hours is None:
        open_hours = [
            {"day_index": d, "start_time": "09:00", "end_time": "21:00"} for d in range(7)
        ]
        warnings.append(
            "open_hours is a placeholder (09:00-21:00 daily) — replace with the "
            "store's real hours before submitting to DoorDash."
        )

    categories: dict[str, dict] = {}
    for sort_id, item in enumerate(catalog_items):
        category = categories.setdefault(
            item["category"],
            {
                "name": _category_label(item["category"], locale),
                "subtitle": "",
                "merchant_supplied_id": f"cat-{_slugify(item['category'])}",
                "active": True,
                "sort_id": len(categories),
                "items": [],
            },
        )
        category["items"].append(
            {
                "name": item[f"name_{locale}"],
                "description": item[f"description_{locale}"],
                "merchant_supplied_id": item["sku_id"],
                "active": item["active"],
                "sort_id": sort_id,
                "price": _to_minor_units(item["price_jpy"]),
                "tax_rate": 0.0,
            }
        )

    payload = {
        "reference": f"catalog-export-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}",
        "store": {"merchant_supplied_id": store_merchant_id, "provider_type": "doordash"},
        "open_hours": open_hours,
        "special_hours": [],
        "menu": {
            "name": f"{store_name} Menu" if locale == "en" else f"{store_name} メニュー",
            "subtitle": "",
            "active": True,
            "categories": list(categories.values()),
        },
    }
    return payload, warnings


def to_shopify_inventory_csv(catalog_items: list[dict], location: str = "Default") -> str:
    """Shopify's dedicated Inventory CSV — a separate file from the product
    CSV, for exactly this use case: updating stock levels without touching
    name/price/description
    (help.shopify.com/en/manual/products/inventory/setup/inventory-csv).
    Handle + SKU identify the existing product/variant; Location must match
    a real Shopify location name exactly (case-sensitive); "On hand (new)"
    is the quantity to set.

    "On hand (new)" is always the true physical count, including for items
    below their reorder threshold — this file represents real inventory
    data, not a publish/unpublish decision, so it should never report a
    fabricated 0 to force an "out of stock" appearance. If you want Shopify
    itself to treat a below-threshold-but-nonzero count as unavailable, that
    policy belongs in Shopify's own inventory settings for the product, not
    in this file. (Contrast with DoorDash's is_active flag below, which *is*
    a publish/unpublish decision, not a physical count.)
    """
    fieldnames = ["Handle", "SKU", "Location", "On hand (new)"]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()

    for item in catalog_items:
        writer.writerow(
            {
                "Handle": f"{_slugify(item['name_en'])}-{item['sku_id'].lower()}",
                "SKU": item["sku_id"],
                "Location": location,
                "On hand (new)": item["quantity_available"],
            }
        )

    return buf.getvalue()


def to_doordash_availability_update(
    catalog_items: list[dict], chunk_size: int = 40
) -> list[list[dict]]:
    """DoorDash's item-availability ("86ing") update
    (developer.doordash.com/en-US/docs/marketplace/how_to/item_status/):
    PUT /api/v1/stores/{merchant_supplied_id}/items/status with a flat array
    of {merchant_supplied_id, is_active} — deliberately the lightest
    possible operation, for exactly this use case (frequent availability
    flips without re-publishing the whole menu). merchant_supplied_id here
    is the *item's* ID (our sku_id), matching what to_doordash_menu()
    already assigned each item when the full catalog was first published —
    this only works after that initial publish has happened at least once.

    DoorDash caps requests at 40 items; this returns a list of chunks ready
    to POST one at a time rather than a single oversized payload.
    """
    updates = [
        {"merchant_supplied_id": item["sku_id"], "is_active": item["active"]}
        for item in catalog_items
    ]
    return [updates[i : i + chunk_size] for i in range(0, len(updates), chunk_size)]


def export_catalog(
    ingest_result: dict,
    sku_db_path: Path = SKU_DB_PATH,
    store_merchant_id: str = "store-001",
    store_name: str = "Retailer",
    default_low_stock_threshold: int = 1,
    override_threshold: Optional[int] = None,
    export_mode: Literal["full_catalog", "stock_update"] = "full_catalog",
    shopify_location: str = "Default",
) -> dict:
    """Run the catalog-export pipeline: build the canonical catalog from an
    ingest.py result, then render the configured platform adapters.

    export_mode="full_catalog" (the default, and the only mode that makes
    sense for a brand-new item) renders the full Shopify product CSV and
    DoorDash Menu Push — name, description, price, category, everything.

    export_mode="stock_update" renders the lightweight Shopify Inventory CSV
    and chunked DoorDash availability updates instead — matches the real
    operational pattern where a catalog is set up once (or updated in
    occasional waves) but *availability* changes every day. Only makes sense
    for items already published via a prior full_catalog export.

    See build_catalog() for threshold semantics.
    """
    sku_db = load_sku_database(sku_db_path)
    split = build_catalog(
        ingest_result,
        sku_db,
        default_low_stock_threshold=default_low_stock_threshold,
        override_threshold=override_threshold,
    )

    if export_mode == "stock_update":
        return {
            **split,
            "export_mode": export_mode,
            "shopify_inventory_csv": to_shopify_inventory_csv(
                split["catalog_items"], location=shopify_location
            ),
            "doordash_availability_update": to_doordash_availability_update(
                split["catalog_items"]
            ),
            "warnings": [],
        }

    shopify_csv = {}
    doordash_menu = {}
    warnings: list[str] = []
    for locale in ("en", "ja"):
        shopify_csv[locale] = to_shopify_csv(split["catalog_items"], locale=locale)
        menu, menu_warnings = to_doordash_menu(
            split["catalog_items"], store_merchant_id, store_name, locale=locale
        )
        doordash_menu[locale] = menu
        if locale == "en":  # the placeholder warning is identical per locale
            warnings.extend(menu_warnings)

    return {
        **split,
        "export_mode": export_mode,
        "shopify_csv": shopify_csv,
        "doordash_menu": doordash_menu,
        "warnings": warnings,
    }


if __name__ == "__main__":
    import json
    import sys

    if len(sys.argv) != 2:
        print("Usage: python catalog_export.py <ingest-result.json>")
        sys.exit(1)

    ingest_result = json.loads(Path(sys.argv[1]).read_text())
    result = export_catalog(ingest_result)

    print(f"Catalog-ready items: {len(result['catalog_items'])}")
    print(f"Held for review (anomalous count): {len(result['held_for_review'])}")
    print(f"Unmapped (no SKU match): {len(result['unmapped_items'])}")
    for w in result["warnings"]:
        print(f"WARNING: {w}")

    for locale in ("en", "ja"):
        print(f"\n--- Shopify CSV ({locale}) ---")
        print(result["shopify_csv"][locale])
        print(f"--- DoorDash menu JSON ({locale}) ---")
        print(json.dumps(result["doordash_menu"][locale], indent=2, ensure_ascii=False))

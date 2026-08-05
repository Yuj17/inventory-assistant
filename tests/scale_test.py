"""Does this architecture hold up at 10,000+ SKUs, and does it cost more to
run there? Two separate questions, tested separately:

1. Token/API cost — the SKU database is never dumped into the prompt; Claude
   only sees it through the lookup_sku tool, which always returns at most 3
   candidates regardless of database size. So token cost per item should be
   flat, independent of catalog size. Verified empirically below with a real
   API call at both scales (small, real cost) rather than just asserted.

2. Lookup latency — pure local compute (free either way), but the naive
   per-candidate difflib matcher this project started with does NOT scale
   for free with catalog size: benchmarked at ~430ms per lookup call at
   10,000 SKUs, which is 15-20+ seconds of pure added latency on a 50-item
   count sheet. ingest.py now uses an indexed rapidfuzz search instead
   (see build_sku_search_index / lookup_sku_candidates) — this script
   benchmarks both, for the record.

The synthetic 10k+ database is generated entirely offline from the 88 real
SKUs (pack-size/flavor variants) — no LLM calls, no cost, for exactly this
reason: scale-testing the architecture doesn't require paying to generate
10,000 individually-crafted products.
"""

import json
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ingest import (
    SKU_DB_PATH,
    build_sku_search_index,
    ingest_csv,
    load_sku_database,
    lookup_sku_candidates,
)

# Kept alongside sku_database.json at the repo root (not under tests/),
# consistent with every other generated/data artifact in this project.
SCALED_DB_PATH = Path(__file__).resolve().parent.parent / "sku_database_scaled_10k.json"

VARIANT_SUFFIXES_EN = [
    "Mini", "Family Pack", "Value Size", "Large", "Travel Size", "2-Pack",
    "3-Pack", "Limited Edition", "Original", "New Flavor", "Refill",
    "Economy Pack", "Single", "Jumbo", "Compact",
]
VARIANT_SUFFIXES_JA = [
    "ミニ", "ファミリーパック", "お徳用", "大容量", "携帯用", "2個パック",
    "3個パック", "数量限定", "オリジナル", "新フレーバー", "詰め替え用",
    "エコノミーパック", "シングル", "ジャンボ", "コンパクト",
]

TEST_QUERIES = [
    "green tea", "curry roux", "senbei", "醤油", "toilet paper",
    "AA batteries", "vitamin c", "dog food", "notebook", "yogurt",
    "frozen gyoza", "instant ramen", "chocolate bar", "milk", "bento",
]


def generate_scaled_db(base_db: list[dict], target_count: int = 10_000) -> list[dict]:
    rng = random.Random(42)
    scaled = list(base_db)  # keep every real SKU as-is, id 1:1 with the real DB
    variant_num = 0

    while len(scaled) < target_count:
        base = rng.choice(base_db)
        idx = rng.randrange(len(VARIANT_SUFFIXES_EN))
        variant_num += 1
        new_sku = {
            **base,
            "sku_id": f"{base['sku_id']}-V{variant_num}",
            "name_en": f"{base['name_en']} ({VARIANT_SUFFIXES_EN[idx]})",
            "name_ja": f"{base['name_ja']}（{VARIANT_SUFFIXES_JA[idx]}）",
            "aliases": base["aliases"] + [VARIANT_SUFFIXES_EN[idx].lower()],
        }
        scaled.append(new_sku)

    return scaled


def _naive_difflib_lookup(query: str, sku_db: list[dict], limit: int = 3) -> None:
    """The original implementation, kept here only so this script can show
    exactly what was fixed and by how much — not used anywhere else."""
    import difflib

    query_norm = query.strip().lower()
    scored = []
    for sku in sku_db:
        names = [sku["name_en"], sku["name_ja"]] + sku.get("aliases", [])
        best = max(difflib.SequenceMatcher(None, query_norm, n.lower()).ratio() for n in names)
        scored.append((best, sku))
    scored.sort(key=lambda x: x[0], reverse=True)


def benchmark(sku_db: list[dict], queries: list[str], label: str) -> None:
    n = len(sku_db)

    t0 = time.perf_counter()
    for q in queries:
        _naive_difflib_lookup(q, sku_db)
    naive_ms = (time.perf_counter() - t0) / len(queries) * 1000

    t0 = time.perf_counter()
    index = build_sku_search_index(sku_db)
    index_build_ms = (time.perf_counter() - t0) * 1000

    t0 = time.perf_counter()
    for q in queries:
        lookup_sku_candidates(q, sku_db, search_index=index)
    indexed_ms = (time.perf_counter() - t0) / len(queries) * 1000

    print(f"{label} ({n} SKUs):")
    print(f"  naive difflib scan:      {naive_ms:7.1f} ms/lookup")
    print(f"  indexed rapidfuzz:       {indexed_ms:7.2f} ms/lookup "
          f"(+{index_build_ms:.1f} ms once to build the index per ingestion)")
    print(f"  speedup:                 {naive_ms / indexed_ms:.0f}x")
    return naive_ms, indexed_ms


if __name__ == "__main__":
    base_db = load_sku_database()

    print("=== Step 1: lookup latency benchmark (zero API cost) ===")
    benchmark(base_db, TEST_QUERIES, "Base DB")
    print()

    if SCALED_DB_PATH.exists():
        scaled_db = json.loads(SCALED_DB_PATH.read_text())["skus"]
        print(f"Reusing existing scaled DB ({len(scaled_db)} SKUs)\n")
    else:
        scaled_db = generate_scaled_db(base_db, target_count=10_000)
        SCALED_DB_PATH.write_text(json.dumps({"skus": scaled_db}, ensure_ascii=False))
        print(f"Generated scaled DB: {len(scaled_db)} SKUs -> {SCALED_DB_PATH}\n")

    benchmark(scaled_db, TEST_QUERIES, "Scaled DB")

    print("\n=== Step 2: real API cost comparison (small, real cost) ===")
    test_csv = (
        "item,quantity,unit\n"
        "Bottled Green Tea 500ml,45,bottle\n"
        "Curry Roux Block,10,box\n"
        "Vitamin C Tablets 60ct,15,box\n"
    )

    usage_small: list = []
    ingest_csv(test_csv, sku_db_path=SKU_DB_PATH, usage_log=usage_small)
    small_in = sum(u.input_tokens for u in usage_small)
    small_out = sum(u.output_tokens for u in usage_small)

    usage_large: list = []
    ingest_csv(test_csv, sku_db_path=SCALED_DB_PATH, usage_log=usage_large)
    large_in = sum(u.input_tokens for u in usage_large)
    large_out = sum(u.output_tokens for u in usage_large)

    print(f"Against {len(base_db)}-SKU DB:    {small_in} in / {small_out} out tokens")
    print(f"Against {len(scaled_db)}-SKU DB: {large_in} in / {large_out} out tokens")
    print(f"Token difference: {large_in - small_in:+d} in / {large_out - small_out:+d} out")

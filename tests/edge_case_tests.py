"""Robustness test suite: throws a wide range of malformed, empty, huge, and
otherwise weird inputs at ingest.py and checks it fails cleanly (a specific
IngestError with a clear message) or degrades gracefully (empty result)
instead of crashing with a raw traceback.

Split into FREE cases (caught by validation before any API call — no cost)
and API cases (need a real Claude call to see how the model itself handles
weird-but-not-invalid content). Run with `python tests/edge_case_tests.py`
from the repo root.
"""

import io
import random
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ingest import (
    IngestError,
    decode_csv_bytes,
    ingest_csv,
    ingest_csv_bytes,
    ingest_image,
    validate_image_bytes,
)


@dataclass
class Case:
    name: str
    is_free: bool
    run: Callable[[], object]
    expect: str  # "error:<ExceptionClassName>" or "graceful"
    note: str = ""


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _white_image_bytes(size=(600, 800)) -> bytes:
    return _png_bytes(Image.new("RGB", size, (255, 255, 255)))


def _unrelated_photo_bytes(size=(600, 800)) -> bytes:
    # A generated abstract pattern — visually complex, but not remotely a
    # count sheet. Checks the model doesn't hallucinate inventory items out
    # of unrelated image content.
    rng = np.random.default_rng(42)
    arr = rng.integers(0, 255, (size[1], size[0], 3), dtype=np.uint8)
    img = Image.fromarray(arr).filter(__import__("PIL.ImageFilter", fromlist=["GaussianBlur"]).GaussianBlur(8))
    return _png_bytes(img)


def _large_volume_csv(n_rows: int = 80) -> bytes:
    items = [
        "Bottled Green Tea 500ml", "Canned Coffee Black 185g", "Mineral Water 2L",
        "Rice Crackers (Senbei) 12pk", "Potato Chips Consomme 60g", "Chocolate Bar 45g",
        "Instant Ramen Cup", "White Rice 5kg Bag", "Soy Sauce 1L", "Miso Paste 750g",
        "Onigiri Rice Ball (Salmon)", "Bento Box Standard", "Sandwich Ham & Egg",
        "Toilet Paper 12 Roll Pack", "Dish Soap 400ml", "AA Batteries 4-pack",
        "Frozen Gyoza 12pc", "Ice Cream Cup Vanilla", "Milk 1L Carton", "Yogurt Cup 4-pack",
    ]
    rng = random.Random(5)
    lines = ["item,quantity,unit"]
    for i in range(n_rows):
        item = items[i % len(items)]
        qty = rng.randint(3, 60)
        lines.append(f"{item},{qty},unit{i}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _quantity_edge_cases_csv() -> bytes:
    return (
        "item,quantity,unit\n"
        "Bottled Green Tea 500ml,45,bottle\n"
        "Instant Ramen Cup,many,cup\n"
        "Soy Sauce 1L,N/A,bottle\n"
        "AA Batteries 4-pack,-5,pack\n"
        "Bento Box Standard,?,box\n"
    ).encode("utf-8")


def _shift_jis_csv() -> bytes:
    return "item,quantity,unit\n緑茶,45,本\n醤油,12,本\n味噌,9,個\n".encode("cp932")


def _garbage_not_csv() -> bytes:
    return (
        "This is just a paragraph of ordinary prose that someone accidentally "
        "saved with a .csv extension. It has no rows, no columns, and nothing "
        "resembling an inventory count. There are no items or quantities here "
        "at all, just sentences about nothing in particular."
    ).encode("utf-8")


CASES: list[Case] = [
    # --- FREE: caught by validation before any API call --------------------
    Case("empty_csv", True, lambda: ingest_csv_bytes(b""), "error:EmptyInputError"),
    Case("whitespace_only_csv", True, lambda: ingest_csv_bytes(b"   \n\t\n  "), "error:EmptyInputError"),
    Case("empty_image", True, lambda: validate_image_bytes(b""), "error:EmptyInputError"),
    Case(
        "corrupted_image_bytes", True,
        lambda: validate_image_bytes(b"not a real image, just some random bytes 12345"),
        "error:InvalidImageError",
    ),
    Case(
        "shift_jis_decodes_cleanly", True,
        lambda: decode_csv_bytes(_shift_jis_csv()),
        "graceful", "Should decode to readable Japanese text without raising.",
    ),

    # --- API: needs a real Claude call to observe behavior ------------------
    Case(
        "headers_only_csv", False,
        lambda: ingest_csv_bytes(b"item,quantity,unit\n"),
        "graceful", "Header row only, no data — should return items: [] cleanly.",
    ),
    Case(
        "garbage_not_csv", False,
        lambda: ingest_csv_bytes(_garbage_not_csv()),
        "graceful", "Not CSV at all — should return items: [], not hallucinate.",
    ),
    Case(
        "large_volume_csv_80_rows", False,
        lambda: ingest_csv_bytes(_large_volume_csv(80)),
        "graceful", "Stress test for MAX_TOKENS/truncation on a big upload.",
    ),
    Case(
        "quantity_edge_cases", False,
        lambda: ingest_csv_bytes(_quantity_edge_cases_csv()),
        "graceful", "Non-numeric ('many', 'N/A', '?') and negative quantities.",
    ),
    Case(
        "shift_jis_full_pipeline", False,
        lambda: ingest_csv_bytes(_shift_jis_csv()),
        "graceful", "Real Japanese Excel-style export, end to end.",
    ),
    Case(
        "blank_white_image", False,
        lambda: _ingest_image_bytes(_white_image_bytes()),
        "graceful", "No content at all — should return items: [], not invent items.",
    ),
    Case(
        "unrelated_photo_image", False,
        lambda: _ingest_image_bytes(_unrelated_photo_bytes()),
        "graceful", "Not a count sheet at all — should return items: [].",
    ),
]


def _ingest_image_bytes(raw_bytes: bytes) -> dict:
    import os
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        tmp.write(raw_bytes)
        tmp_path = tmp.name
    try:
        return ingest_image(tmp_path)
    finally:
        os.remove(tmp_path)


def run(only_free: bool = False) -> int:
    failures = 0
    ran = 0
    for case in CASES:
        if only_free and not case.is_free:
            continue
        ran += 1
        label = "FREE" if case.is_free else "API "
        try:
            result = case.run()
        except Exception as exc:
            got = f"error:{type(exc).__name__}"
            if case.expect == got:
                print(f"[{label}] PASS  {case.name:30} -> raised {type(exc).__name__} as expected")
            else:
                failures += 1
                print(f"[{label}] FAIL  {case.name:30} -> raised {type(exc).__name__} ({exc}); "
                      f"expected {case.expect}")
            continue

        if case.expect.startswith("error:"):
            failures += 1
            print(f"[{label}] FAIL  {case.name:30} -> did not raise; expected {case.expect}")
            continue

        # "graceful" cases: just confirm no crash, and summarize what we got
        if isinstance(result, dict) and "items" in result:
            count = len(result["items"])
            print(f"[{label}] PASS  {case.name:30} -> {count} item(s) extracted. {case.note}")
        else:
            print(f"[{label}] PASS  {case.name:30} -> completed without error. {case.note}")

    print(f"\n{ran - failures}/{ran} cases behaved as expected.")
    return failures


if __name__ == "__main__":
    only_free = "--free-only" in sys.argv
    sys.exit(1 if run(only_free=only_free) else 0)

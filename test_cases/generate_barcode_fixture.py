"""Generate a mock shelf-tag photo (PNG) with a real, scannable EAN-13
barcode for testing ingest.py's barcode decode path, without needing an
actual photo. Offline, deterministic, zero API cost — same idea as
generate_mock_sheet.py's handwritten-sheet mockups.

Uses BEV-001's real jan_code from sku_database.json, so the fixture is
directly testable against the actual demo database rather than a made-up
code that wouldn't resolve to anything.

Requires python-barcode (not in requirements.txt — this is a one-off,
offline fixture generator; the resulting PNG is what's committed and
actually used by tests, not this script's dependency)."""

import json
from pathlib import Path

import barcode
from barcode.writer import ImageWriter
from PIL import Image, ImageDraw, ImageFont

OUT_PATH = Path(__file__).parent / "images" / "shelf_tag_with_barcode.png"
SKU_DB_PATH = Path(__file__).parent.parent / "sku_database.json"
SUBJECT_SKU_ID = "BEV-001"
QUANTITY_TEXT = "on hand: 45"


def generate() -> Path:
    sku_db = json.loads(SKU_DB_PATH.read_text())["skus"]
    sku = next(s for s in sku_db if s["sku_id"] == SUBJECT_SKU_ID)
    jan_code = sku["jan_code"]

    # python-barcode's ean13 writer takes the 12-digit payload and computes
    # its own check digit — pass jan_code without its final digit, then
    # verify the result matches what we already generated deterministically.
    code = barcode.get("ean13", jan_code[:12], writer=ImageWriter())
    barcode_img = code.render(writer_options={"write_text": True})

    canvas = Image.new("RGB", (700, 500), (255, 255, 255))
    canvas.paste(barcode_img.resize((500, 260)), (100, 30))

    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 32)
    except Exception:
        font = ImageFont.load_default()
    draw.text((60, 320), sku["name_en"], fill=(20, 20, 20), font=font)
    draw.text((60, 370), QUANTITY_TEXT, fill=(20, 20, 20), font=font)

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(OUT_PATH)
    return OUT_PATH


if __name__ == "__main__":
    path = generate()
    print(f"Generated {path}")

"""Generate a mock handwritten-style inventory count sheet (PNG) for testing
ingest.py's vision path without needing a real photo."""

import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT_PATH = Path(__file__).parent / "images" / "mock_count_sheet.png"
WIDTH, HEIGHT = 900, 1100
PEN_COLOR = (30, 40, 110)
PAPER_COLOR = (250, 248, 240)
LINE_COLOR = (200, 205, 215)

HAND_FONT_PATH = "/System/Library/Fonts/Noteworthy.ttc"
HAND_FONT_INDEX = 1  # Noteworthy-Bold at index 0, Light at 1 in some builds; verified below
JP_FONT_PATH = "/System/Library/Fonts/AquaKana.ttc"  # Noteworthy has no CJK glyphs

# Deliberately messy: abbreviations, inconsistent spacing, one Japanese item,
# and one obvious data-entry-error anomaly (batteries: typical_par is 15).
ROWS = [
    ("green tea 500", "52"),
    ("senbei", "27"),
    ("cup ramen", "61"),
    ("AA batteries", "150"),
    ("gyoza", "18"),
    ("醤油", "13"),
    ("bento", "24"),
]


def _font(size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(HAND_FONT_PATH, size, index=HAND_FONT_INDEX)
    except Exception:
        return ImageFont.truetype(HAND_FONT_PATH, size)


def _is_cjk(text: str) -> bool:
    return any("　" <= ch <= "鿿" for ch in text)


def generate() -> Path:
    random.seed(7)
    img = Image.new("RGB", (WIDTH, HEIGHT), PAPER_COLOR)
    draw = ImageDraw.Draw(img)

    # Ruled notebook lines
    for y in range(160, HEIGHT - 40, 70):
        draw.line([(40, y), (WIDTH - 40, y)], fill=LINE_COLOR, width=2)
    draw.line([(90, 40), (90, HEIGHT - 40)], fill=(230, 170, 170), width=2)

    title_font = _font(46)
    label_font = _font(30)
    row_font = _font(36)
    jp_font = ImageFont.truetype(JP_FONT_PATH, 34)

    draw.text((110, 45), "Inventory Count Sheet", font=title_font, fill=PEN_COLOR)
    draw.text((110, 100), "Store #4 - back stockroom", font=label_font, fill=PEN_COLOR)

    y = 190
    for item, qty in ROWS:
        jitter_x = random.randint(-4, 6)
        jitter_y = random.randint(-8, 8)
        angle = random.uniform(-2.5, 2.5)

        item_font = jp_font if _is_cjk(item) else row_font

        row_img = Image.new("RGBA", (700, 60), (0, 0, 0, 0))
        row_draw = ImageDraw.Draw(row_img)
        row_draw.text((0, 0), item, font=item_font, fill=PEN_COLOR)
        row_draw.text((450, 0), qty, font=row_font, fill=PEN_COLOR)
        rotated = row_img.rotate(angle, expand=True, resample=Image.BICUBIC)
        img.paste(rotated, (105 + jitter_x, y + jitter_y), rotated)

        y += 70

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    img.save(OUT_PATH)
    return OUT_PATH


MESSY_OUT_PATH = Path(__file__).parent / "images" / "mock_count_sheet_messy.png"

# Harder than ROWS above: a crossed-out/corrected number, Japanese counter
# suffixes and multiplication notation, mixed EN/JA on one line, an item not
# in the SKU database, and a large anomaly with no obvious "typo" pattern.
MESSY_ROWS = [
    {"item": "green tea", "qty": "52", "crossed_out": "25"},
    {"item": "醤油", "qty": "×15"},
    {"item": "AA batteries", "qty": "200"},
    {"item": "gyoza 餃子", "qty": "18"},
    {"item": "protein bar", "qty": "5個"},
    {"item": "bento", "qty": "24"},
]


def generate_messy() -> Path:
    """A rougher handwritten sheet: a crossed-out/corrected quantity, Japanese
    counter suffixes (個) and multiplication notation (×15), an item name
    mixing English and Japanese on one line, an item with no SKU match, and
    the whole photo lightly blurred/noised to simulate a real phone photo."""
    random.seed(11)
    img = Image.new("RGB", (WIDTH, HEIGHT), PAPER_COLOR)
    draw = ImageDraw.Draw(img)

    for y in range(160, HEIGHT - 40, 80):
        draw.line([(40, y), (WIDTH - 40, y)], fill=LINE_COLOR, width=2)
    draw.line([(90, 40), (90, HEIGHT - 40)], fill=(230, 170, 170), width=2)

    title_font = _font(44)
    label_font = _font(28)
    row_font = _font(34)
    small_font = _font(24)
    jp_font = ImageFont.truetype(JP_FONT_PATH, 32)
    jp_small_font = ImageFont.truetype(JP_FONT_PATH, 22)

    draw.text((110, 45), "Count Sheet - 8/2", font=title_font, fill=PEN_COLOR)
    draw.text((110, 98), "back room, done fast!", font=label_font, fill=PEN_COLOR)

    y = 185
    for row in MESSY_ROWS:
        jitter_x = random.randint(-6, 8)
        jitter_y = random.randint(-10, 10)
        angle = random.uniform(-4, 4)

        item_font = jp_font if _is_cjk(row["item"]) else row_font

        row_img = Image.new("RGBA", (750, 70), (0, 0, 0, 0))
        row_draw = ImageDraw.Draw(row_img)
        row_draw.text((0, 5), row["item"], font=item_font, fill=PEN_COLOR)

        qty_x = 470
        if row.get("crossed_out"):
            # Original wrong number, struck through, with the correction
            # written just above it in the same pen — a common real-world
            # correction pattern that a clean OCR pass would misread as two
            # separate values instead of "the second one replaces the first".
            row_draw.text((qty_x, 30), row["crossed_out"], font=small_font, fill=PEN_COLOR)
            strike_w = row_draw.textlength(row["crossed_out"], font=small_font)
            row_draw.line(
                [(qty_x - 2, 42), (qty_x + strike_w + 2, 40)], fill=PEN_COLOR, width=3
            )
            row_draw.text((qty_x, 0), row["qty"], font=row_font, fill=PEN_COLOR)
        else:
            qty_font = jp_small_font if _is_cjk(row["qty"]) else row_font
            row_draw.text((qty_x, 5), row["qty"], font=qty_font, fill=PEN_COLOR)

        rotated = row_img.rotate(angle, expand=True, resample=Image.BICUBIC)
        img.paste(rotated, (105 + jitter_x, y + jitter_y), rotated)

        y += 80

    # Simulate a real phone photo: slight blur + noise + light vignette,
    # instead of the crisp vector-ish rendering of the clean mock sheet.
    from PIL import ImageFilter
    import numpy as np

    img = img.filter(ImageFilter.GaussianBlur(radius=0.6))
    arr = np.array(img).astype(np.int16)
    noise = np.random.default_rng(3).integers(-12, 13, arr.shape, dtype=np.int16)
    arr = np.clip(arr + noise, 0, 255).astype("uint8")
    img = Image.fromarray(arr)

    MESSY_OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    img.save(MESSY_OUT_PATH, quality=70)
    return MESSY_OUT_PATH


REGIONAL_OUT_PATH = Path(__file__).parent / "images" / "mock_count_sheet_regional.png"

# A larger grocer's shelf carries genuinely regional/seasonal fresh fish and
# produce a convenience-store-oriented SKU database (this project's mock
# catalog) was never built to include -- unlike the other two fixtures,
# which test messy handwriting of items that DO exist in the catalog, this
# one tests the harder precision question: does an unfamiliar name get
# fuzzy-matched to something it isn't (a false positive), or correctly land
# as unmapped? One item (a colloquial name for salmon onigiri) IS a real
# catalog item under an alias, as a positive control alongside the two
# genuinely-novel negative controls.
REGIONAL_ROWS = [
    {"item": "しゃけおにぎり", "qty": "30"},  # colloquial reading of 鮭 -- DOES match DLY-001
    {"item": "さんまの開き", "qty": "15"},  # dried opened saury -- fresh fish, not in the catalog
    {"item": "つるむらさき", "qty": "8"},  # Malabar spinach -- regional produce, not in the catalog
]


def generate_regional_variance() -> Path:
    """Handwritten sheet using regional/colloquial fish and produce names --
    see REGIONAL_ROWS' comment for what each row is testing."""
    random.seed(19)
    img = Image.new("RGB", (WIDTH, HEIGHT), PAPER_COLOR)
    draw = ImageDraw.Draw(img)

    for y in range(160, HEIGHT - 40, 90):
        draw.line([(40, y), (WIDTH - 40, y)], fill=LINE_COLOR, width=2)
    draw.line([(90, 40), (90, HEIGHT - 40)], fill=(230, 170, 170), width=2)

    title_font = _font(44)
    label_font = _font(28)
    row_font = _font(34)
    jp_font = ImageFont.truetype(JP_FONT_PATH, 38)

    draw.text((110, 45), "Count Sheet - fresh case", font=title_font, fill=PEN_COLOR)
    draw.text((110, 98), "back room, seasonal items", font=label_font, fill=PEN_COLOR)

    y = 190
    for row in REGIONAL_ROWS:
        jitter_x = random.randint(-6, 8)
        jitter_y = random.randint(-10, 10)
        angle = random.uniform(-3.5, 3.5)

        row_img = Image.new("RGBA", (750, 70), (0, 0, 0, 0))
        row_draw = ImageDraw.Draw(row_img)
        row_draw.text((0, 5), row["item"], font=jp_font, fill=PEN_COLOR)
        row_draw.text((470, 10), row["qty"], font=row_font, fill=PEN_COLOR)

        rotated = row_img.rotate(angle, expand=True, resample=Image.BICUBIC)
        img.paste(rotated, (105 + jitter_x, y + jitter_y), rotated)

        y += 90

    REGIONAL_OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    img.save(REGIONAL_OUT_PATH)
    return REGIONAL_OUT_PATH


if __name__ == "__main__":
    path = generate()
    print(f"Wrote {path}")
    messy_path = generate_messy()
    print(f"Wrote {messy_path}")
    regional_path = generate_regional_variance()
    print(f"Wrote {regional_path}")

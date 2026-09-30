#!/usr/bin/env python3
"""tg-avatar-healthbar - a 0-100 indicator drawn over an avatar.

Standalone renderer: takes an image, a number and a style, writes a PNG.
No external services, no credentials, no network access - only Pillow and
local files. Publishing lives in a separate file, publish.py: drawing and
access to someone's account have no business sharing a process.

    python3 scripts/render.py --avatar me.jpg --value 83
    python3 scripts/render.py --avatar me.jpg --value 83 --shape heart --palette ice
    python3 scripts/render.py --avatar faces/ --value 83   # face set: one picture per band
    python3 scripts/render.py --list       # shapes, palettes, placements + numbers

Prints the absolute path of the finished PNG to stdout.

The geometry and the digit glyphs were carried over from a production script
that has been running hourly on a live account since 09.2026. The decisions
below came out of measurements, not taste; each comment says which fact closes
the decision it describes.
"""

from __future__ import annotations

import argparse
import math
import re
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

# --------------------------------------------------------------------------
# Grid
# --------------------------------------------------------------------------
# The indicator is drawn on a logical 64x64 grid and scaled up to the canvas
# side WITHOUT smoothing: one cell = side/64 pixels. That is why the side is
# always rounded to a multiple of 64 - otherwise cells come out at different
# widths and the cross goes crooked. Geometry was approved on a 1024 canvas
# (16 px per cell).
GRID = 64
MAX_SIDE = 2048      # ceiling, so a stray 8K file cannot eat all the memory
MIN_SIDE = 256       # below this the digit stops reading even at full size
SAFE_FRACTION = 0.95  # everything drawn must fit inside 95% of the inscribed
                      # circle: Telegram crops avatars to a circle nearly
                      # everywhere except the profile screen

# Real Telegram avatar sizes, measured on a device, physical px. The profile
# screen is almost a full-width square and everything reads there; the other
# places are smaller, and they are the ones that decide.
TG_SIZES = {176: "chat list", 152: "stories", 116: "notification",
            88: "smallest in the wild"}
READABLE_STROKE = 2.0   # digit stroke in physical pixels, below which the
                        # number stops reading at a glance

# --------------------------------------------------------------------------
# Digits: OWN GLYPHS, 5x7 matrix, right angles only
# --------------------------------------------------------------------------
# The PressStart2P TTF font was thrown out after the fact: it distinguishes
# digits by BEVELLED CORNERS, and 83 read as 93 at FULL size, with no
# downscaling at all. A bevel is the first thing to die on any resize and on
# any quick glance.
# The distinctions here are deliberate: 6 is open at the TOP RIGHT, 9 is open
# at the BOTTOM LEFT, 8 is closed on both halves - that splits the 6-8-9-0
# family the font died on.
DIGITS = {
    "0": ("11111", "10001", "10001", "10001", "10001", "10001", "11111"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "11111"),
    "2": ("11111", "00001", "00001", "11111", "10000", "10000", "11111"),
    "3": ("11111", "00001", "00001", "01111", "00001", "00001", "11111"),
    "4": ("10001", "10001", "10001", "11111", "00001", "00001", "00001"),
    "5": ("11111", "10000", "10000", "11111", "00001", "00001", "11111"),
    "6": ("11100", "10000", "10000", "11111", "10001", "10001", "11111"),
    "7": ("11111", "00001", "00001", "00011", "00010", "00010", "00010"),
    "8": ("11111", "10001", "10001", "11111", "10001", "10001", "11111"),
    "9": ("11111", "10001", "10001", "11111", "00001", "00001", "00111"),
}
DIGIT_GAP = 2      # gap between glyphs in glyph cells; at 1 the outlines merge
DIGIT_SCALE = 76   # glyph cell = canvas side / DIGIT_SCALE, rounded to a whole
                   # pixel - otherwise the glyph edge lands on a fractional
                   # boundary and the stroke goes ragged. 76 is the LARGEST
                   # cell at which a three-digit 100 still fits inside 95% of
                   # the circle.

# --------------------------------------------------------------------------
# Palettes
# --------------------------------------------------------------------------
# ink   - plate outline and digit outline
# full  - filled part of the field, this is what drains
# empty - spent part of the field
# mark  - the sign (cross, heart) and the digits; the sign stays whole at any
#         value
#
# Threshold is 3:1 (WCAG non-text contrast) across THREE pairs at once:
#   full/empty  - can you see how much is left;
#   mark/full   - is the sign visible on the filled part;
#   mark/empty  - is the sign visible on the spent part (it lies on both).
# `render.py --list` prints the numbers; the same numbers are captioned on
# assets/palettes.png.
# There is exactly one exception and it is an honest one: `medkit` is the
# approved production palette with full/empty = 1.74, meaning the fill level is
# told apart by HUE rather than lightness. It is left as is, and `medkit-hi`
# sits next to it - same red, same white cross, darker spent part, pair at 3.3.
PALETTES = {
    "medkit": {"ink": "#090b0c", "full": "#f12829", "empty": "#53585a", "mark": "#f4f4ed",
               "note": "approved production: medkit, red field, white cross"},
    "medkit-hi": {"ink": "#090b0c", "full": "#f12829", "empty": "#2b2e30", "mark": "#f4f4ed",
                  "note": "same medkit, darker spent part: level reads by lightness"},
    "emerald": {"ink": "#04120a", "full": "#19a05e", "empty": "#13291d", "mark": "#f2fff7",
                "note": "growth, charge, goal progress"},
    "amber": {"ink": "#140d02", "full": "#c47404", "empty": "#2e2410", "mark": "#fff6e6",
              "note": "warm, calmer than red: fatigue without alarm"},
    "ice": {"ink": "#050d12", "full": "#1f86d6", "empty": "#162836", "mark": "#f4fbff",
            "note": "cold, does not shout: focus, sleep, water"},
    "violet": {"ink": "#0c0714", "full": "#7b4fe0", "empty": "#231c38", "mark": "#f7f2ff",
               "note": "neutral in meaning: not health, any counter"},
    # mono has a dark sign, and the digit outline cannot be the same black as
    # the plate outline: the digit would vanish inside itself. The "outline"
    # key is the digit outline, defaulting to ink.
    "mono": {"ink": "#000000", "full": "#f2f2ec", "empty": "#82827c", "mark": "#0a0a0a",
             "outline": "#f2f2ec",
             "note": "maximum contrast, best at 88 px: dark sign, light field"},
}

# --------------------------------------------------------------------------
# Shapes
# --------------------------------------------------------------------------
# cross/heart - a 15x15 cell plate on the grid, the field drains BOTTOM TO TOP,
#               the sign always stays whole (checked: filling the sign itself
#               is not an option, a white sign on a white portrait disappears
#               at low values);
# bar         - a horizontal segmented bar along the bottom, drains right to
#               left;
# ring        - an arc along the avatar edge, the only NON-pixel shape: it is
#               drawn with smoothing, because a stair-stepped circle reads as
#               dirt at small sizes.
SHAPES = ("cross", "heart", "bar", "ring")

# Plate before the shift: frame (25,37,39,51), dropped by one cell when pasted.
PLATE = (25, 37, 39, 51)
PLATE_FIELD = (26, 38, 38, 50)   # inner field, 13x13 cells
PLATE_ROWS = 13                  # fill rows

# Cross: 3x9 vertical, 9x3 horizontal, centred on the plate.
CROSS_V = (31, 40, 33, 48)
CROSS_H = (28, 43, 36, 45)

# Heart 11x9, top left corner at (27,40). Right angles only, like the digits.
HEART = ("01110001110",
         "11111011111",
         "11111111111",
         "11111111111",
         "01111111110",
         "00111111100",
         "00011111000",
         "00001110000",
         "00000100000")

# Bar: frame (14,42,49,50), field 34 cells wide, 7 segments of 4 cells.
BAR_PLATE = (14, 42, 49, 50)
BAR_FIELD_X = 15
BAR_FIELD_Y = (43, 49)
BAR_SEGMENTS = 7
BAR_SEG_W = 4
BAR_SEG_GAP = 1

# Ring: fractions of half the side.
RING_OUTER = 0.945
RING_INNER = 0.893

# Plate shift from the centre, in cells. Approved: the far left position on the
# bottom arc, -14/-8 cells (that is -224/-128 px on a 1024 canvas). No further:
# the corners of the plate with the digit leave 95% of the circle and Telegram
# cuts them off.
PLACEMENTS = {
    "bottom-left": (-14, -8),
    "bottom-right": (13, -8),   # not 14: the plate is 15 cells wide, its middle
                                # sits at 32.5, so the mirror of the grid centre
                                # is 13
    "bottom-center": (0, -4),
    "top-left": (-14, -18),
}
# The bar and the ring need no shift: the bar already spans the bottom edge and
# the ring is anchored to the rim of the circle.
SHAPE_PLACEMENTS = {
    "cross": tuple(PLACEMENTS),
    "heart": tuple(PLACEMENTS),
    "bar": ("bottom-center",),
    "ring": ("bottom-center",),
}
DEFAULTS = {"shape": "cross", "palette": "medkit", "place": "bottom-left"}


# --------------------------------------------------------------------------
# Contrast
# --------------------------------------------------------------------------
def rgb(color: str) -> tuple[int, int, int]:
    color = color.lstrip("#")
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def luminance(color: str) -> float:
    def chan(v: float) -> float:
        v /= 255.0
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (chan(c) for c in rgb(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    """WCAG contrast ratio. Threshold for non-text graphics is 3:1."""
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return round((hi + 0.05) / (lo + 0.05), 2)


def palette_contrast(name: str) -> dict[str, float]:
    p = PALETTES[name]
    return {"full/empty": contrast(p["full"], p["empty"]),
            "mark/full": contrast(p["mark"], p["full"]),
            "mark/empty": contrast(p["mark"], p["empty"])}


# --------------------------------------------------------------------------
# Digits
# --------------------------------------------------------------------------
def numeral_bitmap(text: str) -> Image.Image:
    """Number mask in glyph cells, with a one cell empty frame for the outline."""
    width = len(text) * 5 + (len(text) - 1) * DIGIT_GAP
    mask = Image.new("1", (width + 2, 9))
    d = ImageDraw.Draw(mask)
    for i, ch in enumerate(text):
        left = 1 + i * (5 + DIGIT_GAP)
        for row, line in enumerate(DIGITS[ch]):
            for col, on in enumerate(line):
                if on == "1":
                    d.point((left + col, 1 + row), fill=1)
    return mask


def numeral_masks(text: str) -> tuple[Image.Image, Image.Image]:
    """Black digit body and light ink, both in glyph cells.

    The body is the ink plus the enclosed holes inside 0, 6, 8 and 9 plus a one
    cell ring: the ring alone does not reach the middle of a hole, and the
    portrait used to show through there - the digit shimmered from the inside.
    The outline is needed for contrast, not geometry: without it the digit
    drops to 1.68:1 on light areas of a portrait.
    """
    bits = numeral_bitmap(text)
    solid = bits.convert("L")
    ImageDraw.floodfill(solid, (0, 0), 128)
    body = solid.point(lambda v: 0 if v == 128 else 255).filter(ImageFilter.MaxFilter(3))
    return body, bits


def numeral_cells(text: str) -> tuple[float, float]:
    """Number bounding box IN GRID CELLS (not in glyph cells)."""
    bits = numeral_bitmap(text)
    k = GRID / DIGIT_SCALE
    return bits.size[0] * k, bits.size[1] * k


def draw_numeral(side: int, text: str, cx_cells: float, top_cells: float,
                 pal: dict) -> Image.Image:
    """The number, already at canvas scale.

    A glyph cell is a whole number of canvas pixels and the upscale is strictly
    NEAREST: only that keeps the stroke the same thickness across every glyph.
    """
    body, bits = numeral_masks(text)
    unit = max(1, round(side / DIGIT_SCALE))
    block = (bits.size[0] * unit, bits.size[1] * unit)
    cell = side / GRID
    x = round(cx_cells * cell - block[0] / 2)
    # the outline frame lands on the last plate row, so the two outlines meet
    y = round(top_cells * cell) - unit
    layer = Image.new("RGBA", (side, side))
    d = ImageDraw.Draw(layer)
    d.bitmap((x, y), body.resize(block, Image.NEAREST), fill=pal.get("outline", pal["ink"]))
    d.bitmap((x, y), bits.resize(block, Image.NEAREST), fill=pal["mark"])
    return layer


# --------------------------------------------------------------------------
# Plate and bar on the 64x64 grid
# --------------------------------------------------------------------------
def _plate(pct: int, shape: str, pal: dict) -> Image.Image:
    plate = Image.new("RGBA", (GRID, GRID))
    d = ImageDraw.Draw(plate)
    d.rounded_rectangle(PLATE, radius=3, fill=pal["ink"])

    field = Image.new("1", (GRID, GRID))
    ImageDraw.Draw(field).rounded_rectangle(PLATE_FIELD, radius=2, fill=1)
    d.bitmap((0, 0), field, fill=pal["empty"])

    rows = math.ceil(PLATE_ROWS * pct / 100)  # at zero no full colour is left
    band = Image.new("1", (GRID, GRID))
    bottom = PLATE_FIELD[3]
    ImageDraw.Draw(band).rectangle((0, bottom - rows + 1, GRID - 1, GRID - 1), fill=1)
    d.bitmap((0, 0), ImageChops.logical_and(field, band), fill=pal["full"])

    mark = Image.new("1", (GRID, GRID))
    md = ImageDraw.Draw(mark)
    if shape == "cross":
        md.rectangle(CROSS_V, fill=1)
        md.rectangle(CROSS_H, fill=1)
    else:
        for row, line in enumerate(HEART):
            for col, on in enumerate(line):
                if on == "1":
                    md.point((27 + col, 40 + row), fill=1)
    d.bitmap((0, 0), mark, fill=pal["mark"])  # the sign stays whole at any value

    layer = Image.new("RGBA", (GRID, GRID))
    layer.paste(plate, (0, 1))  # the plate is dropped by one cell
    return layer


def _bar(pct: int, pal: dict) -> Image.Image:
    layer = Image.new("RGBA", (GRID, GRID))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle(BAR_PLATE, radius=3, fill=pal["ink"])
    top, bottom = BAR_FIELD_Y
    cells = BAR_SEGMENTS * BAR_SEG_W
    filled = math.ceil(cells * pct / 100)
    done = 0
    for seg in range(BAR_SEGMENTS):
        x0 = BAR_FIELD_X + seg * (BAR_SEG_W + BAR_SEG_GAP)
        for c in range(BAR_SEG_W):
            colour = pal["full"] if done < filled else pal["empty"]
            d.rectangle((x0 + c, top, x0 + c, bottom), fill=colour)
            done += 1
    return layer


def _ring(side: int, pct: int, pal: dict) -> Image.Image:
    """Arc along the rim. The only smoothed shape: drawn at 4x and downscaled."""
    ss = 4
    big = side * ss
    layer = Image.new("RGBA", (big, big))
    d = ImageDraw.Draw(layer)
    half = big / 2
    outer, inner = half * RING_OUTER, half * RING_INNER
    pad = half * (1 - RING_OUTER)
    box_out = (pad, pad, big - pad, big - pad)
    thin = (outer - inner) * 0.18  # arc outline, the same ink as the plate

    def annulus(start: float, end: float, colour: str) -> None:
        ring = Image.new("L", (big, big))
        rd = ImageDraw.Draw(ring)
        rd.pieslice(box_out, start, end, fill=255)
        hole = half - inner
        rd.ellipse((hole, hole, big - hole, big - hole), fill=0)
        d.bitmap((0, 0), ring, fill=colour)

    # the arc runs from 12 o'clock clockwise; 0 for pieslice is 3 o'clock
    annulus(-90, 270, pal["empty"])
    if pct > 0:
        annulus(-90, -90 + 360 * pct / 100, pal["full"])
    # a thin outline outside and inside, otherwise the arc melts into a light
    # portrait
    d.ellipse((pad, pad, big - pad, big - pad), outline=pal["ink"], width=round(thin))
    hole = half - inner
    d.ellipse((hole, hole, big - hole, big - hole), outline=pal["ink"], width=round(thin))
    return layer.resize((side, side), Image.LANCZOS)


# --------------------------------------------------------------------------
# Assembling the indicator
# --------------------------------------------------------------------------
def anchor(shape: str, place: str) -> tuple[tuple[int, int, int, int] | None, float, float]:
    """Sign bounding box in cells AFTER the shift plus the digit anchor.

    The anchor is (centre x, top y).
    """
    if shape in ("cross", "heart"):
        dx, dy = PLACEMENTS[place]
        box = (PLATE[0] + dx, PLATE[1] + 1 + dy, PLATE[2] + dx, PLATE[3] + 1 + dy)
        return box, 32.5 + dx, box[3] + 1
    if shape == "bar":
        return BAR_PLATE, (BAR_PLATE[0] + BAR_PLATE[2]) / 2 + 0.5, BAR_PLATE[3] + 1
    return None, 32.0, 50.0  # ring


def geometry_check(shape: str, place: str, text: str = "100") -> dict:
    """How close everything drawn comes to 95% of the circle, in cells."""
    box, cx, top = anchor(shape, place)
    limit = GRID / 2 * SAFE_FRACTION
    worst = 0.0
    if box is not None:
        for x in (box[0], box[2] + 1):
            for y in (box[1], box[3] + 1):
                worst = max(worst, math.hypot(x - 32, y - 32))
    w, h = numeral_cells(text)
    unit = GRID / DIGIT_SCALE
    for x in (cx - w / 2, cx + w / 2):
        for y in (top - unit, top - unit + h):
            worst = max(worst, math.hypot(x - 32, y - 32))
    return {"worst_radius_cells": round(worst, 2),
            "limit_cells": round(limit, 2),
            "margin_cells": round(limit - worst, 2),
            "fits": worst <= limit}


def resolve_place(shape: str, place: str | None) -> str:
    """The default placement depends on the shape: bar and ring need no shift."""
    if place is None:
        default = DEFAULTS["place"]
        return default if default in SHAPE_PLACEMENTS[shape] else SHAPE_PLACEMENTS[shape][0]
    return place


def overlay(side: int, value: int, shape: str = "cross", palette: str = "medkit",
            place: str | None = None, digit: bool = True) -> Image.Image:
    """Transparent indicator layer at canvas size."""
    place = resolve_place(shape, place)
    validate(shape, palette, place)
    pct = max(0, min(100, int(round(value))))
    pal = PALETTES[palette]
    if shape == "ring":
        layer = _ring(side, pct, pal)
    else:
        grid = _bar(pct, pal) if shape == "bar" else _plate(pct, shape, pal)
        if shape in ("cross", "heart"):
            shifted = Image.new("RGBA", (GRID, GRID))
            shifted.paste(grid, PLACEMENTS[place])
            grid = shifted
        layer = grid.resize((side, side), Image.NEAREST)
    if digit:
        _, cx, top = anchor(shape, place)
        layer = Image.alpha_composite(layer, draw_numeral(side, str(pct), cx, top, pal))
    return layer


def validate(shape: str, palette: str, place: str) -> None:
    if shape not in SHAPES:
        raise SystemExit(f"unknown shape {shape!r}; available: {', '.join(SHAPES)}")
    if palette not in PALETTES:
        raise SystemExit(f"unknown palette {palette!r}; available: {', '.join(PALETTES)}")
    if place not in PLACEMENTS:
        raise SystemExit(f"unknown placement {place!r}; available: {', '.join(PLACEMENTS)}")
    if place not in SHAPE_PLACEMENTS[shape]:
        raise SystemExit(f"shape {shape!r} only lives in {', '.join(SHAPE_PLACEMENTS[shape])}, "
                         f"not in {place!r}")


# --------------------------------------------------------------------------
# Face sets: a different picture for each band of the scale
# --------------------------------------------------------------------------
# A face set is a DIRECTORY of images whose file name ends in a number:
#
#     faces/  face-100.png  face-80.png  face-60.png  face-40.png  face-20.png
#
# The number is the VALUE THE PICTURE STANDS FOR, and the picture covers the
# band from its own number down to the next number present in the set. With
# the five files above, face-80 runs from 61 to 80 and face-100 from 81 to 100.
# Outside the outermost numbers the nearest picture is kept: a set that stops
# at 20 still renders a 3, a set that stops at 90 still renders a 100.
#
# The number is read as a LABEL and not as a lower bound on purpose. Everybody
# names the healthy face `face-100` - that is what the production set this
# skill came out of does. Under a lower-bound reading that file would be shown
# for exactly one value out of 101 and the best face would look broken.
#
# Any count of files works - two, three, ten: the bands are read off whatever
# is actually in the directory, nothing about "five faces" is hard-coded.
#
# The picture changes in STEPS while the digit and the fill stay continuous: 63
# is the face of the 80 band with 63 on the plate and the field filled to 63%.
# The band is chosen from the SAME value that goes on the plate - otherwise a
# health of 80.4 would print 80 next to the face of the 100 band and the image
# would contradict itself.
FACE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
FACE_NUMBER = re.compile(r"(\d{1,3})$")


def face_set(folder: Path) -> list[tuple[int, Path]]:
    """Bands found in a directory, lowest label first."""
    found: dict[int, Path] = {}
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() not in FACE_SUFFIXES:
            continue
        match = FACE_NUMBER.search(path.stem)
        if match and 0 <= int(match.group(1)) <= 100:
            found.setdefault(int(match.group(1)), path)
    if not found:
        raise SystemExit(
            f"no face set in {folder}: expected image files whose name ends in "
            f"the value they stand for - face-100.png, face-80.png, face-20.png "
            f"and so on ({', '.join(FACE_SUFFIXES)})")
    return sorted(found.items())


def face_for(bands: list[tuple[int, Path]], value: int) -> Path:
    """The picture for a value: the lowest label that still covers it."""
    for label, path in bands:
        if value <= label:
            return path
    return bands[-1][1]


def source_for(avatar: Path, value: int) -> Path:
    """What to draw on: a file is taken as given, a directory as a face set."""
    if not avatar.is_dir():
        return avatar
    bands = face_set(avatar)
    chosen = face_for(bands, value)
    print(f"face set: {len(bands)} bands in {avatar}, value {value} -> "
          f"{chosen.name}", file=sys.stderr)
    return chosen


# --------------------------------------------------------------------------
# Compositing
# --------------------------------------------------------------------------
def square(img: Image.Image) -> Image.Image:
    """Centre square with a side that is a multiple of the indicator grid.

    The multiple is mandatory: otherwise cells come out at different widths and
    the sign goes crooked. The side loss is at most 63 px (1254 -> 1216, 3%).
    """
    side = min(img.size)
    img = img.crop(((img.size[0] - side) // 2, (img.size[1] - side) // 2,
                    (img.size[0] + side) // 2, (img.size[1] + side) // 2))
    target = max(GRID, min(side, MAX_SIDE) // GRID * GRID)
    if target != side:
        img = img.resize((target, target), Image.LANCZOS)
    return img


def render(avatar: Path, value: int, out: Path, shape: str = "cross",
           palette: str = "medkit", place: str | None = None,
           digit: bool = True) -> Path:
    img = square(Image.open(source_for(avatar, value)).convert("RGB"))
    side = img.size[0]
    if side < MIN_SIDE:
        print(f"warning: side is {side} px, the digit already falls apart at "
              f"that size - use an image of at least {MIN_SIDE} px", file=sys.stderr)
    hud = overlay(side, value, shape, palette, place, digit)
    out.parent.mkdir(parents=True, exist_ok=True)
    Image.alpha_composite(img.convert("RGBA"), hud).convert("RGB").save(out)
    return out.resolve()


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def print_table() -> None:
    print("SHAPES")
    for s in SHAPES:
        print(f"  {s:<7} placements: {', '.join(SHAPE_PLACEMENTS[s])}")
    print("\nPALETTES (WCAG contrast, 3:1 graphics threshold on all three pairs)")
    print(f"  {'name':<10} {'full/empty':>11} {'mark/full':>10} {'mark/empty':>11}   note")
    for name in PALETTES:
        c = palette_contrast(name)
        low = [k for k, v in c.items() if v < 3.0]
        flag = "" if not low else f"  <- below 3:1: {', '.join(low)}"
        print(f"  {name:<10} {c['full/empty']:>11} {c['mark/full']:>10} "
              f"{c['mark/empty']:>11}   {PALETTES[name]['note']}{flag}")
    print("\nPLACEMENTS (margin to the circle edge, in 64-grid cells; value 100)")
    for s in SHAPES:
        for p in SHAPE_PLACEMENTS[s]:
            g = geometry_check(s, p)
            print(f"  {s:<7} {p:<14} radius {g['worst_radius_cells']:>5} "
                  f"of {g['limit_cells']}, margin {g['margin_cells']:>5} "
                  f"{'ok' if g['fits'] else 'OUTSIDE THE CIRCLE'}")


def readability(side: int) -> dict:
    """What the indicator becomes at a given size. Everything in physical px."""
    cell = side / GRID
    unit = side / DIGIT_SCALE
    return {"side_px": side,
            "plate_px": round(15 * cell, 1),      # the plate is 15x15 cells
            "cross_stroke_px": round(3 * cell, 1),  # cross bar is 3 cells
            "fill_row_px": round(cell, 2),          # one fill row out of 13
            "ring_band_px": round((RING_OUTER - RING_INNER) * side / 2, 1),
            "digit_stroke_px": round(unit, 2),      # glyph stroke is one cell
            "digit_height_px": round(7 * unit, 1),
            "number_width_px": round(19 * unit, 1)}  # three glyphs: 5+2+5+2+5


def print_advice() -> None:
    """Recommendations as NUMBERS, not adjectives. Computed from the constants."""
    print("WHAT SURVIVES AT REAL TELEGRAM SIZES (physical pixels)")
    print(f"  {'size':>7}  {'plate':>7} {'cross':>6} {'row':>5} {'ring':>7} "
          f"{'digit stroke':>12} {'number 100':>10}   verdict")
    for side, where in TG_SIZES.items():
        m = readability(side)
        if m["digit_stroke_px"] >= READABLE_STROKE:
            verdict = "everything reads, number included"
        elif m["digit_stroke_px"] >= READABLE_STROKE * 0.75:
            verdict = "number at the limit, shape and level hold"
        else:
            verdict = "number does not read: shape and level carry it"
        print(f"  {side:>4} px  {m['plate_px']:>7} {m['cross_stroke_px']:>6} "
              f"{m['fill_row_px']:>5} {m['ring_band_px']:>7} "
              f"{m['digit_stroke_px']:>12} {m['number_width_px']:>10}   "
              f"{verdict} ({where})")
    print(f"\n  The stroke readability threshold is {READABLE_STROKE} physical pixels. "
          f"That is what sets\n  DIGIT_SCALE={DIGIT_SCALE}: any larger and a "
          f"three-digit 100 stops fitting inside 95% of the circle.")
    print("\nWHAT FOLLOWS FROM THIS")
    print("  1. The number is precision up close (profile, 176 px), "
          "not recognition from afar.")
    print("  2. Recognition from afar rests on the shape of the sign and the "
          "fill level: both visible at every size.")
    print("  3. Contrast: 3:1 threshold on full/empty, mark/full, mark/empty. "
          "See --list.")
    print("  4. Placement: the whole indicator sits inside 95% of the inscribed "
          "circle, otherwise Telegram cuts the corner off.")


def main() -> None:
    ap = argparse.ArgumentParser(
        description="A 0-100 indicator over an avatar. Prints the path to the PNG.")
    ap.add_argument("--avatar", type=Path,
                    help="source image (PNG/JPG), or a DIRECTORY holding a face "
                         "set - face-100.png, face-80.png, ... - out of which "
                         "the band matching --value is picked")
    ap.add_argument("--value", type=int, help="value 0-100")
    ap.add_argument("--shape", default=DEFAULTS["shape"], choices=SHAPES)
    ap.add_argument("--palette", default=DEFAULTS["palette"], choices=list(PALETTES))
    ap.add_argument("--place", default=None, choices=list(PLACEMENTS),
                    help="defaults to bottom-left, and to bottom-center for bar and ring")
    ap.add_argument("--no-digit", action="store_true", help="no number, fill only")
    ap.add_argument("--out", type=Path, help="where to write; defaults to next to the source")
    ap.add_argument("--overlay-only", action="store_true",
                    help="only the transparent indicator layer, without an image")
    ap.add_argument("--side", type=int, default=1024, help="side for --overlay-only")
    ap.add_argument("--list", action="store_true", help="show shapes, palettes and numbers")
    ap.add_argument("--advise", action="store_true",
                    help="recommendations as numbers: what survives at Telegram sizes")
    args = ap.parse_args()

    if args.list:
        print_table()
        return
    if args.advise:
        print_advice()
        return

    if args.value is None:
        ap.error("--value 0-100 is required")
    value = max(0, min(100, args.value))

    if args.overlay_only:
        out = args.out or Path(f"overlay-{args.shape}-{args.palette}-{value}.png")
        side = max(GRID, args.side // GRID * GRID)
        out.parent.mkdir(parents=True, exist_ok=True)
        overlay(side, value, args.shape, args.palette, args.place,
                not args.no_digit).save(out)
        print(out.resolve())
        return

    if not args.avatar:
        ap.error("--avatar path-to-image-or-face-set-directory is required")
    if not args.avatar.exists():
        raise SystemExit(f"no such file or directory: {args.avatar}")
    out = args.out or args.avatar.with_name(f"{args.avatar.stem}-hp{value}.png")
    print(render(args.avatar, value, out, args.shape, args.palette,
                 args.place, not args.no_digit))


if __name__ == "__main__":
    main()

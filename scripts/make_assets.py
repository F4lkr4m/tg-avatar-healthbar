#!/usr/bin/env python3
"""Builds everything under assets/ from code. Nothing there is drawn by hand.

    python3 scripts/make_assets.py        # rebuild assets/ from scratch

Produces:
  assets/palettes.png        - PALETTE SHEET: every palette side by side with
                               contrast numbers. This is the mandatory first
                               screen of the conversation with a person.
  assets/shapes.png          - shape sheet: medkit, heart, bar, ring.
  assets/placements.png      - placement sheet with the margin to the circle.
  assets/values.png          - one shape at values 0, 20, 41, 65, 83, 100.
  assets/sizes.png           - real Telegram sizes: 176, 152, 116, 88 px.
  assets/example.png         - the hero image for README.md.
  assets/demo-canvas.png     - synthetic target background (light and dark half).
  assets/faces.png           - FACE SHEET: the example face set, each band with
                               the indicator drawn on it.
  assets/scales/*.png        - READY-MADE SCALES: transparent 1024x1024 layers,
                               every shape in every palette, value 100.
"""

from __future__ import annotations

import json
import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

import render as R

HERE = Path(__file__).resolve().parent
ASSETS = HERE.parent / "assets"

# Real Telegram avatar sizes - one source of truth, render.TG_SIZES.
TG_SIZES = tuple(R.TG_SIZES)

BG = "#14161a"
FG = "#e8e8e2"
DIM = "#9aa0a6"

FONT_CANDIDATES = (
    "/System/Library/Fonts/Helvetica.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "C:/Windows/Fonts/arial.ttf",
)


def font(size: int) -> ImageFont.ImageFont:
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default(size)


# --------------------------------------------------------------------------
# Synthetic background
# --------------------------------------------------------------------------
def demo_canvas(side: int = 1024, seed: int = 7) -> Image.Image:
    """Target background: a dark half and a light half in one frame.

    The indicator has to read on both. There is deliberately no real portrait
    in the repository: other people's faces and other people's rights do not
    belong in a public repo. The range is wide on purpose - brightness from 12
    to 246: it was exactly on the light part that an unoutlined digit dropped
    to 1.68:1.
    """
    rnd = random.Random(seed)
    img = Image.new("RGB", (side, side))
    px = img.load()
    for y in range(side):
        for x in range(side):
            # diagonal: bottom left dark, top right light
            t = 0.62 * (x / side) + 0.38 * (1 - y / side)
            t = min(1.0, max(0.0, (t - 0.12) / 0.76))
            px[x, y] = (int(12 + 234 * t),
                        int(14 + 224 * t ** 1.08),
                        int(20 + 202 * t ** 1.2))
    blobs = Image.new("L", (side, side), 128)
    bd = ImageDraw.Draw(blobs)
    for _ in range(22):
        cx, cy = rnd.uniform(0, side), rnd.uniform(0, side)
        rad = rnd.uniform(side * 0.06, side * 0.2)
        bd.ellipse((cx - rad, cy - rad, cx + rad, cy + rad),
                   fill=rnd.choice((30, 60, 200, 235)))
    blobs = blobs.filter(ImageFilter.GaussianBlur(side / 26))
    shade = Image.merge("RGB", (blobs, blobs, blobs))
    return Image.blend(img, shade, 0.22)


def circle(img: Image.Image) -> Image.Image:
    """Like Telegram: the avatar is cropped to a circle everywhere but profile."""
    side = img.size[0]
    mask = Image.new("L", (side * 4, side * 4), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, side * 4 - 1, side * 4 - 1), fill=255)
    out = img.convert("RGBA")
    out.putalpha(mask.resize((side, side), Image.LANCZOS))
    return out


def preview(value: int, shape: str, palette: str, place: str | None,
            side: int = 320, canvas: Image.Image | None = None,
            crop: bool = True) -> Image.Image:
    base = (canvas or DEMO).resize((side, side), Image.LANCZOS)
    shot = Image.alpha_composite(base.convert("RGBA"),
                                 R.overlay(side, value, shape, palette, place))
    return circle(shot) if crop else shot


# --------------------------------------------------------------------------
# Sheet
# --------------------------------------------------------------------------
def wrap(text: str, f: ImageFont.ImageFont, width: int, d: ImageDraw.ImageDraw) -> list[str]:
    """Word wrap: a caption must fit its own tile, not spill into the neighbour."""
    lines: list[str] = []
    line = ""
    for word in text.split():
        probe = f"{line} {word}".strip()
        if line and d.textlength(probe, font=f) > width:
            lines.append(line)
            line = word
        else:
            line = probe
    if line:
        lines.append(line)
    return lines


def sheet(tiles: list[tuple[Image.Image, str, str]], cols: int, title: str,
          footer: str, tile: int = 320, pad: int = 26) -> Image.Image:
    """Contact sheet: tiles in a grid, each with a heading and a line of numbers."""
    f_title, f_name, f_num = font(36), font(24), font(18)
    head, cap, lead = 96, 34, 23
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    wrapped = [wrap(nums, f_num, tile, probe) for _, _, nums in tiles]
    cap_h = cap + lead * max(len(w) for w in wrapped)
    rows = math.ceil(len(tiles) / cols)
    w = pad + cols * (tile + pad)
    foot = wrap(footer, f_num, w - pad * 2, probe)
    h = head + rows * (tile + cap_h + pad) + pad + 22 + 24 * len(foot)
    img = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(img)
    d.text((pad, 30), title, font=f_title, fill=FG)
    for i, (art, name, _) in enumerate(tiles):
        x = pad + (i % cols) * (tile + pad)
        y = head + (i // cols) * (tile + cap_h + pad)
        art = art.resize((tile, tile), Image.LANCZOS)
        img.paste(art, (x, y), art if art.mode == "RGBA" else None)
        d.text((x, y + tile + 6), name, font=f_name, fill=FG)
        for j, line in enumerate(wrapped[i]):
            d.text((x, y + tile + cap + j * lead), line, font=f_num, fill=DIM)
    for j, line in enumerate(foot):
        d.text((pad, h - 24 * len(foot) - 12 + 24 * j), line, font=f_num, fill=DIM)
    return img


def save(img: Image.Image, name: str) -> Path:
    path = ASSETS / name
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)
    print(f"{path}  {img.size[0]}x{img.size[1]}  {path.stat().st_size} B")
    return path


# --------------------------------------------------------------------------
# Sheets
# --------------------------------------------------------------------------
def palettes_sheet() -> None:
    tiles = []
    for name in R.PALETTES:
        c = R.palette_contrast(name)
        nums = (f"full/empty {c['full/empty']}  mark/full {c['mark/full']}"
                f"  mark/empty {c['mark/empty']}")
        low = [k for k, v in c.items() if v < 3.0]
        if low:
            nums += f"  | below 3:1: {', '.join(low)}"
        tiles.append((preview(65, "cross", name, None), name, nums))
    save(sheet(tiles, 4, "PALETTES - pick with your eyes, value 65 of 100",
               "WCAG contrast, 3:1 threshold for non-text graphics; "
               "synthetic background, light and dark half in one frame"),
         "palettes.png")


def shapes_sheet() -> None:
    notes = {
        "cross": "first-aid plate: the field drains, the cross always stays whole",
        "heart": "same mechanics, softer in meaning",
        "bar": "drains right to left, 7 segments",
        "ring": "arc along the rim, the only smoothed shape",
    }
    tiles = []
    for s in R.SHAPES:
        g = R.geometry_check(s, R.resolve_place(s, None))
        tiles.append((preview(65, s, "medkit", None), s,
                      f"{notes[s]} | margin to the circle edge {g['margin_cells']} cells"))
    save(sheet(tiles, 4, "SHAPES - value 65 of 100, palette medkit",
               "64x64 grid, one cell = side/64; everything must fit inside 95% "
               "of the inscribed circle - Telegram crops avatars to a circle"),
         "shapes.png")


def placements_sheet() -> None:
    tiles = []
    for p in R.PLACEMENTS:
        g = R.geometry_check("cross", p)
        why = {"bottom-left": "approved: bottom, furthest left from centre",
               "bottom-right": "mirror of the approved one",
               "bottom-center": "bottom centre, more margin, but argues with the chin",
               "top-left": "top: does not argue with the face, but further from the eye"}[p]
        tiles.append((preview(100, "cross", "medkit", p), p,
                      f"{why} | radius {g['worst_radius_cells']} of {g['limit_cells']}"))
    save(sheet(tiles, 4, "PLACEMENTS - value 100, the widest number",
               "the radius is measured to the furthest corner of the plate and "
               "the digits; the 30.4 cell limit is 95% of the circle"),
         "placements.png")


def values_sheet() -> None:
    tiles = []
    for v in (0, 20, 41, 65, 83, 100):
        tiles.append((preview(v, "cross", "medkit", None), f"value {v}",
                      f"rows filled: {math.ceil(R.PLATE_ROWS * v / 100)} "
                      f"of {R.PLATE_ROWS}"))
    save(sheet(tiles, 6, "VALUES - one shape across the whole range",
               "the field drains row by row bottom to top; at zero no red is "
               "left, but the cross is whole - otherwise at a small size there "
               "is no telling what the thing even is"),
         "values.png")


def sizes_sheet() -> None:
    """The main argument in NUMBERS: what survives at real Telegram sizes."""
    f_title, f_name, f_num = font(36), font(24), font(18)
    variants = [("cross / medkit", "cross", "medkit"),
                ("cross / mono", "cross", "mono"),
                ("ring / medkit", "ring", "medkit")]
    title = "REAL TELEGRAM SIZES - physical pixels, value 83"
    footer = ("176 is the chat list, 152 stories, 116 a notification, 88 the "
              "minimum. No palette saves the digits at 88 px: there only the "
              "shape and the fill level work, and the exact number is what a "
              "person sees when they open the profile.")
    pad, gap, head, label_w = 26, 30, 96, 250
    row_h = max(TG_SIZES) + 76
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    w = max(pad * 2 + sum(s + gap for s in TG_SIZES) + label_w,
            round(probe.textlength(title, font=f_title)) + pad * 2)
    foot = wrap(footer, f_num, w - pad * 2, probe)
    h = head + len(variants) * row_h + 30 + 24 * len(foot)
    img = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(img)
    d.text((pad, 30), title, font=f_title, fill=FG)
    for r, (label, shape, palette) in enumerate(variants):
        y = head + r * row_h
        d.text((pad, y + max(TG_SIZES) // 2), label, font=f_name, fill=FG)
        x = pad + label_w
        for s in TG_SIZES:
            art = preview(83, shape, palette, None, side=1024).resize((s, s), Image.LANCZOS)
            img.paste(art, (x, y), art)
            d.text((x, y + max(TG_SIZES) + 12), f"{s} px", font=f_num, fill=DIM)
            x += s + gap
    for j, line in enumerate(foot):
        d.text((pad, h - 24 * len(foot) - 12 + 24 * j), line, font=f_num, fill=DIM)
    save(img, "sizes.png")


def ready_scales() -> None:
    """Ready-made scales: transparent layers you can composite with anything."""
    out = ASSETS / "scales"
    out.mkdir(parents=True, exist_ok=True)
    made = []
    for shape in R.SHAPES:
        for palette in R.PALETTES:
            layer = R.overlay(1024, 100, shape, palette, None)
            path = out / f"{shape}-{palette}-100.png"
            layer.save(path)
            made.append(path.name)
    print(f"{out}  ready-made scales: {len(made)}")


def example() -> None:
    art = preview(83, "cross", "medkit", None, side=1024, crop=False)
    save(art.convert("RGB"), "example.png")
    save(DEMO, "demo-canvas.png")


def faces_sheet() -> None:
    """The face set: one picture per band, each shown at its own value.

    Built from assets/faces-example/ through the SAME resolver render.py uses,
    so the sheet cannot drift from what the renderer would actually pick.
    """
    folder = ASSETS / "faces-example"
    if not folder.is_dir():
        print(f"{folder}  missing, face sheet skipped")
        return
    bands = R.face_set(folder)
    tiles = []
    for label, path in reversed(bands):
        lower = max((other for other, _ in bands if other < label), default=None)
        span = f"{lower + 1}-{label}" if lower is not None else f"0-{label}"
        art = R.square(Image.open(path).convert("RGB")).resize((512, 512), Image.LANCZOS)
        shot = Image.alpha_composite(art.convert("RGBA"),
                                     R.overlay(512, label, "cross", "medkit", None))
        tiles.append((circle(shot), f"face-{label}.png",
                      f"band {span}, shown here at {label}"))
    save(sheet(tiles, len(tiles),
               "FACE SET - one picture per band, the number and the fill stay continuous",
               "The file name is the value the picture stands for; it covers "
               "everything down to the next number in the set. Any count of "
               "files works - render.py reads the bands off the directory. "
               "Rendered with `--avatar assets/faces-example/ --value N`."),
         "faces.png")


def manifest() -> None:
    data = {
        "shapes": {s: list(R.SHAPE_PLACEMENTS[s]) for s in R.SHAPES},
        "palettes": {n: {**{k: v for k, v in R.PALETTES[n].items() if k != "note"},
                         "contrast": R.palette_contrast(n)} for n in R.PALETTES},
        "placements": {p: R.PLACEMENTS[p] for p in R.PLACEMENTS},
        "geometry": {f"{s}/{p}": R.geometry_check(s, p)
                     for s in R.SHAPES for p in R.SHAPE_PLACEMENTS[s]},
        "telegram_sizes_px": {str(s): {"where": where, **R.readability(s)}
                              for s, where in R.TG_SIZES.items()},
        "readable_stroke_px": R.READABLE_STROKE,
    }
    path = ASSETS / "manifest.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    print(f"{path}  {path.stat().st_size} B")


DEMO = demo_canvas()

if __name__ == "__main__":
    ASSETS.mkdir(parents=True, exist_ok=True)
    palettes_sheet()
    shapes_sheet()
    placements_sheet()
    values_sheet()
    sizes_sheet()
    ready_scales()
    faces_sheet()
    example()
    manifest()

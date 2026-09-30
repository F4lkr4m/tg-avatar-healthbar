#!/usr/bin/env python3
"""Собирает всё содержимое assets/ кодом. Руками там не нарисовано ничего.

    python3 make_assets.py            # пересобрать assets/ целиком

Делает:
  assets/palettes.png        - ЛИСТ ПАЛЕТОК: все палетки рядом, с числами контраста.
                               Это обязательный первый экран разговора с человеком.
  assets/shapes.png          - лист шкал: аптечка, сердце, полоса, кольцо.
  assets/placements.png      - лист расположений с запасом до края круга.
  assets/values.png          - одна шкала на значениях 0, 20, 41, 65, 83, 100.
  assets/sizes.png           - реальные размеры Telegram: 176, 152, 116, 88 px.
  assets/example.png         - картинка для README.
  assets/demo-canvas.png     - синтетический фон-мишень (светлая и тёмная половины).
  assets/scales/*.png        - ГОТОВЫЕ ШКАЛЫ: прозрачные слои 1024x1024,
                               каждая шкала в каждой палетке, значение 100.
"""

from __future__ import annotations

import json
import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

import render as R

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"

# Реальные размеры аватара в Telegram - один источник, render.TG_SIZES.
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
# Синтетический фон
# --------------------------------------------------------------------------
def demo_canvas(side: int = 1024, seed: int = 7) -> Image.Image:
    """Фон-мишень: тёмная половина и светлая половина в одном кадре.

    Индикатор обязан читаться на обеих. Настоящего портрета в репозитории нет
    намеренно: чужие лица и чужие права в публичный репозиторий не кладут.
    Диапазон специально широкий - от 12 до 246 по яркости: именно на светлом
    участке цифра без обводки и падала до 1.68:1.
    """
    rnd = random.Random(seed)
    img = Image.new("RGB", (side, side))
    px = img.load()
    for y in range(side):
        for x in range(side):
            # диагональ: левый низ тёмный, правый верх светлый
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
    """Как Telegram: аватар обрезан в круг везде, кроме экрана профиля."""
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
# Лист
# --------------------------------------------------------------------------
def wrap(text: str, f: ImageFont.ImageFont, width: int, d: ImageDraw.ImageDraw) -> list[str]:
    """Перенос по словам: подпись обязана лечь в ширину плитки, а не в соседа."""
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
    """Контактный лист: плитки в сетке, у каждой заголовок и строка чисел."""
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
# Листы
# --------------------------------------------------------------------------
def palettes_sheet() -> None:
    tiles = []
    for name in R.PALETTES:
        c = R.palette_contrast(name)
        nums = (f"full/empty {c['full/empty']}  mark/full {c['mark/full']}"
                f"  mark/empty {c['mark/empty']}")
        low = [k for k, v in c.items() if v < 3.0]
        if low:
            nums += f"  | ниже 3:1: {', '.join(low)}"
        tiles.append((preview(65, "cross", name, None), name, nums))
    save(sheet(tiles, 4, "ПАЛЕТКИ - выбери глазами, значение 65 из 100",
               "контраст по WCAG, порог для нетекстовой графики 3:1; "
               "фон синтетический, светлая и тёмная половины в одном кадре"),
         "palettes.png")


def shapes_sheet() -> None:
    notes = {
        "cross": "аптечка: убывает красное поле, крест цел всегда",
        "heart": "сердце: та же механика, мягче по смыслу",
        "bar": "полоса: убывает справа налево, 7 сегментов",
        "ring": "кольцо: дуга по краю, единственная сглаженная",
    }
    tiles = []
    for s in R.SHAPES:
        g = R.geometry_check(s, R.resolve_place(s, None))
        tiles.append((preview(65, s, "medkit", None), s,
                      f"{notes[s]} | запас до края круга {g['margin_cells']} клетки"))
    save(sheet(tiles, 4, "ШКАЛЫ - значение 65 из 100, палетка medkit",
               "сетка 64x64, одна клетка = сторона/64; всё обязано лечь "
               "внутрь 95% вписанного круга - Telegram режет аватар в круг"),
         "shapes.png")


def placements_sheet() -> None:
    tiles = []
    for p in R.PLACEMENTS:
        g = R.geometry_check("cross", p)
        why = {"bottom-left": "утверждённое: низ, крайнее левое от центра",
               "bottom-right": "зеркало утверждённого",
               "bottom-center": "по центру низа, запас больше, но спорит с подбородком",
               "top-left": "верх: не спорит с лицом, но дальше от взгляда"}[p]
        tiles.append((preview(100, "cross", "medkit", p), p,
                      f"{why} | радиус {g['worst_radius_cells']} из {g['limit_cells']}"))
    save(sheet(tiles, 4, "РАСПОЛОЖЕНИЯ - значение 100, самое широкое число",
               "радиус считается по самому дальнему углу плашки и цифры; "
               "предел 30.4 клетки это и есть 95% круга"),
         "placements.png")


def values_sheet() -> None:
    tiles = []
    for v in (0, 20, 41, 65, 83, 100):
        tiles.append((preview(v, "cross", "medkit", None), f"значение {v}",
                      f"залито рядов: {math.ceil(R.PLATE_ROWS * v / 100)} "
                      f"из {R.PLATE_ROWS}"))
    save(sheet(tiles, 6, "ЗНАЧЕНИЯ - одна шкала во всём диапазоне",
               "поле убывает рядами снизу вверх; на нуле красного не остаётся, "
               "но крест цел - иначе на мелком размере не понять, что это вообще"),
         "values.png")


def sizes_sheet() -> None:
    """Главный аргумент ЧИСЛАМИ: что выживает на реальных размерах Telegram."""
    f_title, f_name, f_num = font(36), font(24), font(18)
    variants = [("cross / medkit", "cross", "medkit"),
                ("cross / mono", "cross", "mono"),
                ("ring / medkit", "ring", "medkit")]
    title = "РЕАЛЬНЫЕ РАЗМЕРЫ TELEGRAM - физические пиксели, значение 83"
    footer = ("176 - список чатов, 152 - сторис, 116 - уведомление, 88 - минимум. "
              "Цифру на 88 px не спасает ни одна палетка: там работают только "
              "форма и уровень заливки, а точное число человек видит, "
              "когда открывает профиль.")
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
    """Готовые шкалы: прозрачные слои, которые можно наложить чем угодно."""
    out = ASSETS / "scales"
    out.mkdir(parents=True, exist_ok=True)
    made = []
    for shape in R.SHAPES:
        for palette in R.PALETTES:
            layer = R.overlay(1024, 100, shape, palette, None)
            path = out / f"{shape}-{palette}-100.png"
            layer.save(path)
            made.append(path.name)
    print(f"{out}  готовых шкал: {len(made)}")


def example() -> None:
    art = preview(83, "cross", "medkit", None, side=1024, crop=False)
    save(art.convert("RGB"), "example.png")
    save(DEMO, "demo-canvas.png")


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
    example()
    manifest()

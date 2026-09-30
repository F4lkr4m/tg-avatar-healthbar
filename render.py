#!/usr/bin/env python3
"""tg-avatar-healthbar - индикатор 0-100 поверх аватара.

Автономный рендерер: на входе картинка, число и выбранный стиль, на выходе PNG.
Никаких внешних сервисов, никаких ключей, никакого сетевого доступа - только
Pillow и локальные файлы. Публикация вынесена в отдельный файл publish.py:
рисование и доступ к чужому аккаунту не должны жить в одном процессе.

    python3 render.py --avatar me.jpg --value 83
    python3 render.py --avatar me.jpg --value 83 --shape heart --palette ice
    python3 render.py --list          # шкалы, палетки, расположения + числа

Печатает абсолютный путь готового PNG на stdout.

Геометрия и глифы цифр перенесены из боевого скрипта, который крутится каждый
час на живом аккаунте с 09.2026. Решения ниже выстраданы замерами, а не вкусом;
в комментариях написано, каким фактом каждое из них закрыто.
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

# --------------------------------------------------------------------------
# Сетка
# --------------------------------------------------------------------------
# Индикатор рисуется на логической сетке 64x64 и растягивается на сторону
# холста БЕЗ сглаживания: одна клетка = side/64 пикселей. Поэтому сторона
# всегда приводится к кратной 64 - иначе клетки выходят разной ширины и крест
# получается кривым. Геометрия утверждена на холсте 1024 (клетка 16 px).
GRID = 64
MAX_SIDE = 2048      # потолок, чтобы случайный 8K-файл не съел память
MIN_SIDE = 256       # ниже этого цифра перестаёт читаться даже в полном размере
SAFE_FRACTION = 0.95  # всё нарисованное обязано лечь внутрь 95% вписанного круга:
                      # Telegram режет аватар в круг почти везде, кроме профиля

# Реальные размеры аватара в Telegram, замерено на устройстве, физические px.
# Экран профиля - почти квадрат во всю ширину, там читается всё; остальные
# места мельче, и решают они.
TG_SIZES = {176: "список чатов", 152: "сторис", 116: "уведомление",
            88: "самый мелкий из встречающихся"}
READABLE_STROKE = 2.0   # штрих цифры в физических пикселях, ниже которого
                        # число перестаёт читаться на ходу

# --------------------------------------------------------------------------
# Цифры: СОБСТВЕННЫЕ ГЛИФЫ, матрица 5x7, только прямые углы
# --------------------------------------------------------------------------
# TTF-шрифт PressStart2P выброшен после факта: отличия цифр он делает СКОШЕННЫМИ
# УГЛАМИ, и 83 читалось как 93 в ПОЛНОМ размере, без всякого уменьшения. Скос
# умирает первым при любом ресайзе и при беглом взгляде.
# Замысел различий здесь: у 6 верх открыт СПРАВА, у 9 низ открыт СЛЕВА, у 8 обе
# половины замкнуты - это разводит семейство 6-8-9-0, на котором умер шрифт.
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
DIGIT_GAP = 2      # зазор между знаками в клетках глифа; при 1 обводки слипаются
DIGIT_SCALE = 76   # клетка глифа = сторона холста / DIGIT_SCALE, округлённо до
                   # целого пикселя - иначе край глифа ляжет на дробную границу
                   # и штрих станет рваным. 76 - САМАЯ КРУПНАЯ клетка, при
                   # которой трёхзначное 100 целиком влезает в 95% круга.

# --------------------------------------------------------------------------
# Палетки
# --------------------------------------------------------------------------
# ink   - контур плашки и обводка цифры
# full  - заполненная часть поля, она и убывает
# empty - истраченная часть поля
# mark  - знак (крест, сердце) и цифра; знак цел при любом значении
#
# Порог - 3:1 (WCAG non-text contrast) по ТРЁМ парам сразу:
#   full/empty  - видно ли, сколько осталось;
#   mark/full   - виден ли знак на полной части;
#   mark/empty  - виден ли знак на истраченной (знак лежит и там, и там).
# Числа печатает `render.py --list`, они же подписаны на assets/palettes.png.
# Исключение одно и оно честное: `medkit` - утверждённая боевая палетка, у неё
# full/empty = 1.74, то есть уровень заливки различается ОТТЕНКОМ, а не
# светлотой. Она оставлена как есть, а рядом лежит `medkit-hi` - тот же красный
# и тот же белый крест, но истраченная часть темнее, и пара выходит на 3.3.
PALETTES = {
    "medkit": {"ink": "#090b0c", "full": "#f12829", "empty": "#53585a", "mark": "#f4f4ed",
               "note": "утверждённая боевая: аптечка, красное поле, белый крест"},
    "medkit-hi": {"ink": "#090b0c", "full": "#f12829", "empty": "#2b2e30", "mark": "#f4f4ed",
                  "note": "та же аптечка, истраченная часть темнее: уровень читается светлотой"},
    "emerald": {"ink": "#04120a", "full": "#19a05e", "empty": "#13291d", "mark": "#f2fff7",
                "note": "рост, заряд, прогресс цели"},
    "amber": {"ink": "#140d02", "full": "#c47404", "empty": "#2e2410", "mark": "#fff6e6",
              "note": "тёплая, спокойнее красной: усталость без тревоги"},
    "ice": {"ink": "#050d12", "full": "#1f86d6", "empty": "#162836", "mark": "#f4fbff",
            "note": "холодная, не кричит: фокус, сон, вода"},
    "violet": {"ink": "#0c0714", "full": "#7b4fe0", "empty": "#231c38", "mark": "#f7f2ff",
               "note": "нейтральная по смыслу: не здоровье, а любой счётчик"},
    # у mono знак тёмный, и обводка цифры не может быть тем же чёрным, что
    # контур плашки: цифра пропадёт сама в себе. Ключ "outline" - обводка цифры,
    # по умолчанию это ink.
    "mono": {"ink": "#000000", "full": "#f2f2ec", "empty": "#82827c", "mark": "#0a0a0a",
             "outline": "#f2f2ec",
             "note": "максимальный контраст, лучшая на 88 px: знак тёмный, поле светлое"},
}

# --------------------------------------------------------------------------
# Формы
# --------------------------------------------------------------------------
# cross/heart - плашка 15x15 клеток на сетке, поле убывает СНИЗУ ВВЕРХ,
#               знак всегда цел целиком (проверено: заполнять сам знак нельзя,
#               белый знак на белом портрете исчезает на низких значениях);
# bar         - горизонтальная сегментная полоса по низу, убывает справа налево;
# ring        - дуга по краю аватара, единственная НЕ пиксельная форма:
#               рисуется со сглаживанием, потому что ступенчатая окружность
#               на мелком размере читается как грязь.
SHAPES = ("cross", "heart", "bar", "ring")

# Плашка до сдвига: рамка (25,37,39,51), опущенная на клетку при вклейке.
PLATE = (25, 37, 39, 51)
PLATE_FIELD = (26, 38, 38, 50)   # внутреннее поле, 13x13 клеток
PLATE_ROWS = 13                  # рядов заливки

# Крест: вертикаль 3x9, горизонталь 9x3, центр плашки.
CROSS_V = (31, 40, 33, 48)
CROSS_H = (28, 43, 36, 45)

# Сердце 11x9, левый верхний угол в (27,40). Только прямые углы, как у цифр.
HEART = ("01110001110",
         "11111011111",
         "11111111111",
         "11111111111",
         "01111111110",
         "00111111100",
         "00011111000",
         "00001110000",
         "00000100000")

# Полоса: рамка (14,42,49,50), поле 34 клетки шириной, 7 сегментов по 4 клетки.
BAR_PLATE = (14, 42, 49, 50)
BAR_FIELD_X = 15
BAR_FIELD_Y = (43, 49)
BAR_SEGMENTS = 7
BAR_SEG_W = 4
BAR_SEG_GAP = 1

# Кольцо: доли половины стороны.
RING_OUTER = 0.945
RING_INNER = 0.893

# Сдвиг плашки от центра, в клетках. Утверждено: крайнее левое положение по
# нижней дуге, -14/-8 клеток (это -224/-128 px на холсте 1024). Дальше нельзя:
# углы плашки с цифрой выходят за 95% круга, Telegram их срежет.
PLACEMENTS = {
    "bottom-left": (-14, -8),
    "bottom-right": (13, -8),   # не 14: плашка шириной 15 клеток, её середина
                                # стоит на 32.5, зеркало центра сетки - это 13
    "bottom-center": (0, -4),
    "top-left": (-14, -18),
}
# Полосе и кольцу сдвиг не нужен: полоса и так по низу во всю ширину,
# кольцо привязано к краю круга.
SHAPE_PLACEMENTS = {
    "cross": tuple(PLACEMENTS),
    "heart": tuple(PLACEMENTS),
    "bar": ("bottom-center",),
    "ring": ("bottom-center",),
}
DEFAULTS = {"shape": "cross", "palette": "medkit", "place": "bottom-left"}


# --------------------------------------------------------------------------
# Контраст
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
    """Отношение контраста по WCAG. Порог для нетекстовой графики - 3:1."""
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return round((hi + 0.05) / (lo + 0.05), 2)


def palette_contrast(name: str) -> dict[str, float]:
    p = PALETTES[name]
    return {"full/empty": contrast(p["full"], p["empty"]),
            "mark/full": contrast(p["mark"], p["full"]),
            "mark/empty": contrast(p["mark"], p["empty"])}


# --------------------------------------------------------------------------
# Цифра
# --------------------------------------------------------------------------
def numeral_bitmap(text: str) -> Image.Image:
    """Маска числа в клетках глифа, с пустой рамкой в одну клетку под обводку."""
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
    """Чёрное тело цифры и светлая краска, обе в клетках глифа.

    Тело - это краска плюс замкнутые просветы внутри 0, 6, 8 и 9 плюс кольцо в
    одну клетку: кольцо само до середины просвета не достаёт, и туда просвечивал
    портрет - цифра рябила изнутри. Обводка нужна не геометрически, а по
    контрасту: без неё на светлых участках портрета цифра падает до 1.68:1.
    """
    bits = numeral_bitmap(text)
    solid = bits.convert("L")
    ImageDraw.floodfill(solid, (0, 0), 128)
    body = solid.point(lambda v: 0 if v == 128 else 255).filter(ImageFilter.MaxFilter(3))
    return body, bits


def numeral_cells(text: str) -> tuple[float, float]:
    """Габарит числа В КЛЕТКАХ СЕТКИ (не в клетках глифа)."""
    bits = numeral_bitmap(text)
    k = GRID / DIGIT_SCALE
    return bits.size[0] * k, bits.size[1] * k


def draw_numeral(side: int, text: str, cx_cells: float, top_cells: float,
                 pal: dict) -> Image.Image:
    """Цифра, сразу в масштабе холста.

    Клетка глифа - целое число пикселей холста, увеличение строго NEAREST:
    только так штрих остаётся одинаковой толщины во всех знаках.
    """
    body, bits = numeral_masks(text)
    unit = max(1, round(side / DIGIT_SCALE))
    block = (bits.size[0] * unit, bits.size[1] * unit)
    cell = side / GRID
    x = round(cx_cells * cell - block[0] / 2)
    # рамка обводки ложится на последний ряд плашки, их контуры сходятся
    y = round(top_cells * cell) - unit
    layer = Image.new("RGBA", (side, side))
    d = ImageDraw.Draw(layer)
    d.bitmap((x, y), body.resize(block, Image.NEAREST), fill=pal.get("outline", pal["ink"]))
    d.bitmap((x, y), bits.resize(block, Image.NEAREST), fill=pal["mark"])
    return layer


# --------------------------------------------------------------------------
# Плашка и полоса на сетке 64x64
# --------------------------------------------------------------------------
def _plate(pct: int, shape: str, pal: dict) -> Image.Image:
    plate = Image.new("RGBA", (GRID, GRID))
    d = ImageDraw.Draw(plate)
    d.rounded_rectangle(PLATE, radius=3, fill=pal["ink"])

    field = Image.new("1", (GRID, GRID))
    ImageDraw.Draw(field).rounded_rectangle(PLATE_FIELD, radius=2, fill=1)
    d.bitmap((0, 0), field, fill=pal["empty"])

    rows = math.ceil(PLATE_ROWS * pct / 100)  # на нуле полного цвета не остаётся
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
    d.bitmap((0, 0), mark, fill=pal["mark"])  # знак цел при любом значении

    layer = Image.new("RGBA", (GRID, GRID))
    layer.paste(plate, (0, 1))  # плашка опущена на клетку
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
    """Дуга по краю. Единственная сглаженная форма: рисуется в 4x и ужимается."""
    ss = 4
    big = side * ss
    layer = Image.new("RGBA", (big, big))
    d = ImageDraw.Draw(layer)
    half = big / 2
    outer, inner = half * RING_OUTER, half * RING_INNER
    pad = half * (1 - RING_OUTER)
    box_out = (pad, pad, big - pad, big - pad)
    thin = (outer - inner) * 0.18  # контур дуги, тот же ink, что у плашки

    def annulus(start: float, end: float, colour: str) -> None:
        ring = Image.new("L", (big, big))
        rd = ImageDraw.Draw(ring)
        rd.pieslice(box_out, start, end, fill=255)
        hole = half - inner
        rd.ellipse((hole, hole, big - hole, big - hole), fill=0)
        d.bitmap((0, 0), ring, fill=colour)

    # дуга идёт от 12 часов по часовой стрелке; 0 у pieslice - это 3 часа
    annulus(-90, 270, pal["empty"])
    if pct > 0:
        annulus(-90, -90 + 360 * pct / 100, pal["full"])
    # тонкая обводка снаружи и изнутри, иначе дуга плавится в светлый портрет
    d.ellipse((pad, pad, big - pad, big - pad), outline=pal["ink"], width=round(thin))
    hole = half - inner
    d.ellipse((hole, hole, big - hole, big - hole), outline=pal["ink"], width=round(thin))
    return layer.resize((side, side), Image.LANCZOS)


# --------------------------------------------------------------------------
# Сборка индикатора
# --------------------------------------------------------------------------
def anchor(shape: str, place: str) -> tuple[tuple[int, int, int, int] | None, float, float]:
    """Габарит знака в клетках ПОСЛЕ сдвига плюс якорь цифры (центр x, верх y)."""
    if shape in ("cross", "heart"):
        dx, dy = PLACEMENTS[place]
        box = (PLATE[0] + dx, PLATE[1] + 1 + dy, PLATE[2] + dx, PLATE[3] + 1 + dy)
        return box, 32.5 + dx, box[3] + 1
    if shape == "bar":
        return BAR_PLATE, (BAR_PLATE[0] + BAR_PLATE[2]) / 2 + 0.5, BAR_PLATE[3] + 1
    return None, 32.0, 50.0  # ring


def geometry_check(shape: str, place: str, text: str = "100") -> dict:
    """Чем всё нарисованное упирается в 95% круга. Числа - в долях радиуса."""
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
    """Расположение по умолчанию зависит от шкалы: полосе и кольцу сдвиг не нужен."""
    if place is None:
        default = DEFAULTS["place"]
        return default if default in SHAPE_PLACEMENTS[shape] else SHAPE_PLACEMENTS[shape][0]
    return place


def overlay(side: int, value: int, shape: str = "cross", palette: str = "medkit",
            place: str | None = None, digit: bool = True) -> Image.Image:
    """Прозрачный слой индикатора в размере холста."""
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
        raise SystemExit(f"неизвестная шкала {shape!r}; есть: {', '.join(SHAPES)}")
    if palette not in PALETTES:
        raise SystemExit(f"неизвестная палетка {palette!r}; есть: {', '.join(PALETTES)}")
    if place not in PLACEMENTS:
        raise SystemExit(f"неизвестное расположение {place!r}; есть: {', '.join(PLACEMENTS)}")
    if place not in SHAPE_PLACEMENTS[shape]:
        raise SystemExit(f"шкала {shape!r} живёт только в {', '.join(SHAPE_PLACEMENTS[shape])}, "
                         f"а не в {place!r}")


def square(img: Image.Image) -> Image.Image:
    """Квадрат по центру и сторона, кратная сетке индикатора.

    Кратность обязательна: иначе клетки выходят разной ширины и знак кривой.
    Потеря стороны при этом не больше 63 px (1254 -> 1216, это 3%).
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
    img = square(Image.open(avatar).convert("RGB"))
    side = img.size[0]
    if side < MIN_SIDE:
        print(f"предупреждение: сторона {side} px, цифра на таком размере уже "
              f"рассыпается - дайте картинку не меньше {MIN_SIDE} px", file=sys.stderr)
    hud = overlay(side, value, shape, palette, place, digit)
    out.parent.mkdir(parents=True, exist_ok=True)
    Image.alpha_composite(img.convert("RGBA"), hud).convert("RGB").save(out)
    return out.resolve()


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def print_table() -> None:
    print("ШКАЛЫ")
    for s in SHAPES:
        print(f"  {s:<7} расположения: {', '.join(SHAPE_PLACEMENTS[s])}")
    print("\nПАЛЕТКИ (контраст по WCAG, порог для графики 3:1 по всем трём парам)")
    print(f"  {'имя':<10} {'full/empty':>11} {'mark/full':>10} {'mark/empty':>11}   заметка")
    for name in PALETTES:
        c = palette_contrast(name)
        low = [k for k, v in c.items() if v < 3.0]
        flag = "" if not low else f"  <- ниже 3:1: {', '.join(low)}"
        print(f"  {name:<10} {c['full/empty']:>11} {c['mark/full']:>10} "
              f"{c['mark/empty']:>11}   {PALETTES[name]['note']}{flag}")
    print("\nРАСПОЛОЖЕНИЯ (запас до края круга, в клетках сетки 64; с числом 100)")
    for s in SHAPES:
        for p in SHAPE_PLACEMENTS[s]:
            g = geometry_check(s, p)
            print(f"  {s:<7} {p:<14} радиус {g['worst_radius_cells']:>5} "
                  f"из {g['limit_cells']}, запас {g['margin_cells']:>5} "
                  f"{'ok' if g['fits'] else 'ВЫХОД ЗА КРУГ'}")


def readability(side: int) -> dict:
    """Во что превращается индикатор на конкретном размере. Всё в физ. пикселях."""
    cell = side / GRID
    unit = side / DIGIT_SCALE
    return {"side_px": side,
            "plate_px": round(15 * cell, 1),      # плашка 15x15 клеток
            "cross_stroke_px": round(3 * cell, 1),  # перекладина креста 3 клетки
            "fill_row_px": round(cell, 2),          # один ряд заливки из 13
            "ring_band_px": round((RING_OUTER - RING_INNER) * side / 2, 1),
            "digit_stroke_px": round(unit, 2),      # штрих глифа - одна клетка
            "digit_height_px": round(7 * unit, 1),
            "number_width_px": round(19 * unit, 1)}  # три знака: 5+2+5+2+5


def print_advice() -> None:
    """Рекомендации ЧИСЛАМИ, а не прилагательными. Считается из констант."""
    print("ЧТО ВЫЖИВАЕТ НА РЕАЛЬНЫХ РАЗМЕРАХ TELEGRAM (физические пиксели)")
    print(f"  {'размер':>7}  {'плашка':>7} {'крест':>6} {'ряд':>5} {'кольцо':>7} "
          f"{'штрих цифры':>12} {'число 100':>10}   вывод")
    for side, where in TG_SIZES.items():
        m = readability(side)
        if m["digit_stroke_px"] >= READABLE_STROKE:
            verdict = "читается всё, включая число"
        elif m["digit_stroke_px"] >= READABLE_STROKE * 0.75:
            verdict = "число на пределе, форма и уровень надёжны"
        else:
            verdict = "число не читается: работают форма и уровень"
        print(f"  {side:>4} px  {m['plate_px']:>7} {m['cross_stroke_px']:>6} "
              f"{m['fill_row_px']:>5} {m['ring_band_px']:>7} "
              f"{m['digit_stroke_px']:>12} {m['number_width_px']:>10}   "
              f"{verdict} ({where})")
    print(f"\n  Порог читаемости штриха - {READABLE_STROKE} физических пикселя. "
          f"Он и определяет\n  DIGIT_SCALE={DIGIT_SCALE}: крупнее нельзя, "
          f"трёхзначное 100 перестаёт влезать в 95% круга.")
    print("\nЧТО ИЗ ЭТОГО СЛЕДУЕТ")
    print("  1. Число - точность вблизи (профиль, 176 px), а не узнавание издали.")
    print("  2. Узнавание издали держат форма знака и уровень заливки: "
          "их видно на всех размерах.")
    print("  3. Контраст: порог 3:1 по парам full/empty, mark/full, mark/empty. "
          "Смотри --list.")
    print("  4. Расположение: индикатор целиком внутри 95% вписанного круга, "
          "иначе Telegram срежет угол.")


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Индикатор 0-100 поверх аватара. Печатает путь к PNG.")
    ap.add_argument("--avatar", type=Path, help="исходная картинка (PNG/JPG)")
    ap.add_argument("--value", type=int, help="значение 0-100")
    ap.add_argument("--shape", default=DEFAULTS["shape"], choices=SHAPES)
    ap.add_argument("--palette", default=DEFAULTS["palette"], choices=list(PALETTES))
    ap.add_argument("--place", default=None, choices=list(PLACEMENTS),
                    help="по умолчанию bottom-left, а для полосы и кольца bottom-center")
    ap.add_argument("--no-digit", action="store_true", help="без числа, только заливка")
    ap.add_argument("--out", type=Path, help="куда писать; по умолчанию рядом с исходником")
    ap.add_argument("--overlay-only", action="store_true",
                    help="только прозрачный слой индикатора, без картинки")
    ap.add_argument("--side", type=int, default=1024, help="сторона для --overlay-only")
    ap.add_argument("--list", action="store_true", help="показать шкалы, палетки и числа")
    ap.add_argument("--advise", action="store_true",
                    help="рекомендации числами: что выживает на размерах Telegram")
    args = ap.parse_args()

    if args.list:
        print_table()
        return
    if args.advise:
        print_advice()
        return

    if args.value is None:
        ap.error("нужно --value 0-100")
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
        ap.error("нужно --avatar путь к картинке")
    if not args.avatar.exists():
        raise SystemExit(f"нет такого файла: {args.avatar}")
    out = args.out or args.avatar.with_name(f"{args.avatar.stem}-hp{value}.png")
    print(render(args.avatar, value, out, args.shape, args.palette,
                 args.place, not args.no_digit))


if __name__ == "__main__":
    main()

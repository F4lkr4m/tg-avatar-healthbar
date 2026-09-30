# Design notes

Why the indicator looks the way it does. Every number here is computed from the
constants in `scripts/render.py`, not from memory: `--list` and `--advise` print
them, and `assets/manifest.json` carries the same values machine-readable.

## Contents

- Geometry: the 64x64 grid
- Digits: custom 5x7 glyphs
- Contrast: the 3:1 threshold on three pairs
- Readability at real Telegram sizes
- Placement margins
- Decisions closed by fact - do not reinvent these
- Out of scope

## Geometry: the 64x64 grid

The indicator is drawn on a logical 64x64 grid and scaled to the canvas side
with NEAREST, so one cell is exactly `side / 64` pixels. That is why any source
image is cropped to a centre square and then resized to a side that is a
multiple of 64: at a non-multiple side the cells come out at different widths
and the cross goes visibly crooked. The loss is at most 63 px, so 1254 becomes
1216, about 3%.

The ceiling is 2048 px (`MAX_SIDE`), so a stray 8K source cannot eat all the
memory. Below 256 px (`MIN_SIDE`) the renderer still works but prints a warning:
the digit falls apart at that size even at full magnification.

Everything drawn must fit inside 95% of the inscribed circle (`SAFE_FRACTION`),
because Telegram crops avatars to a circle everywhere except the profile screen.

## Digits: custom 5x7 glyphs

The digits are a hand-built 5x7 bitmap font with right angles only, not a TTF.

PressStart2P was tried and thrown out after the fact: it distinguishes digits by
bevelled corners, and 83 read as 93 at full size, with no downscaling at all. A
bevel is the first thing to die on a resize and on a quick glance. The glyphs
here separate the 6-8-9-0 family structurally instead: 6 is open at the top
right, 9 at the bottom left, 8 is closed on both halves.

Two more constants earn their place:

- `DIGIT_GAP = 2` - the gap between glyphs in glyph cells. At 1 the outlines of
  neighbouring digits merge into one blob.
- `DIGIT_SCALE = 76` - the glyph cell is `side / 76`, rounded to a whole pixel so
  the glyph edge never lands on a fractional boundary and the stroke stays even.
  76 is the largest cell at which a three-digit 100 still fits inside 95% of the
  circle.

Each digit carries a closed outline. It is there for contrast, not geometry:
without it the digit drops to 1.68:1 on the light parts of a portrait. The
outline body includes the enclosed holes inside 0, 6, 8 and 9, because a bare
one-cell ring does not reach the middle of a hole and the portrait used to show
through, making the digit shimmer from the inside.

## Contrast: the 3:1 threshold on three pairs

The WCAG non-text contrast threshold of 3:1 is checked on three pairs at once,
because the sign lies on both the filled and the spent part of the field:

| Pair | Question it answers |
|---|---|
| `full/empty` | can you see how much is left |
| `mark/full` | is the sign visible on the filled part |
| `mark/empty` | is the sign visible on the spent part |

`python3 scripts/render.py --list` prints the current numbers (the `note`
column is trimmed here for width):

```
  name        full/empty  mark/full  mark/empty
  medkit            1.74       3.75        6.53   <- below 3:1: full/empty
  medkit-hi          3.3       3.75       12.37
  emerald           4.57       3.28       14.99
  amber             4.25       3.35       14.23
  ice               3.91       3.69       14.44
  violet            3.12       4.73       14.75
  mono              3.44      17.62        5.12
```

`medkit` is the approved production palette and it fails one pair at 1.74: its
fill level is told apart by hue rather than lightness. It is left untouched and
the measurement is flagged honestly in the table; `medkit-hi` sits next to it
with the same red and the same white cross, a darker spent part, and a pair of
3.3. The person picks.

The first versions of `emerald`, `ice` and `violet` came in around 2:1 on
`mark/full`. They were darkened until the measurement passed, not until they
looked right.

## Readability at real Telegram sizes

`python3 scripts/render.py --advise` computes this from the constants:

```
     size    plate  cross   row    ring digit stroke number 100   verdict
   176 px     41.2    8.2  2.75     4.6         2.32       44.0   everything reads, number included (chat list)
   152 px     35.6    7.1  2.38     4.0          2.0       38.0   everything reads, number included (stories)
   116 px     27.2    5.4  1.81     3.0         1.53       29.0   number at the limit, shape and level hold (notification)
    88 px     20.6    4.1  1.38     2.3         1.16       22.0   number does not read: shape and level carry it (smallest in the wild)
```

The readability threshold for a stroke is 2.0 physical pixels. This is why the
value is encoded twice: the shape of the sign and the fill level carry
recognition at every size, and the number carries precision only up close.

## Placement margins

The limit is 30.4 cells, which is 95% of the 64-cell circle. The radius is
measured to the furthest corner of the plate and of the digits, at value 100
because that is the widest number:

```
  cross   bottom-left    radius 29.81 of 30.4, margin  0.59 ok
  cross   bottom-right   radius 29.81 of 30.4, margin  0.59 ok
  cross   bottom-center  radius 25.51 of 30.4, margin  4.89 ok
  cross   top-left       radius 24.37 of 30.4, margin  6.03 ok
  heart   bottom-left    radius 29.81 of 30.4, margin  0.59 ok
  heart   bottom-right   radius 29.81 of 30.4, margin  0.59 ok
  heart   bottom-center  radius 25.51 of 30.4, margin  4.89 ok
  heart   top-left       radius 24.37 of 30.4, margin  6.03 ok
  bar     bottom-center  radius 27.21 of 30.4, margin  3.19 ok
  ring    bottom-center  radius 26.27 of 30.4, margin  4.13 ok
```

`bottom-right` is shifted by +13 cells, not +14. The plate is 15 cells wide so
its middle sits at 32.5, which makes 13 the mirror of the grid centre. At 14 the
furthest corner left the 95% circle by 0.17 of a cell - caught by the analytic
`geometry_check`, not by eye.

## Decisions closed by fact - do not reinvent these

- **The field drains, the sign stays whole.** Filling the sign itself was tried:
  a white cross on a light portrait disappears at low values, exactly where the
  indicator matters most.
- **The outline is even.** A hand-drawn multi-pass outline congeals into a black
  blob at small sizes.
- **The ring is the only smoothed shape.** A stair-stepped circle on a 64 grid
  reads as dirt when small, and "the outline is even" is the older rule.
- **Bar and ring reject `--place`.** The bar already spans the bottom edge and the
  ring is anchored to the rim. Passing a placement to them is an error with the
  list of valid values, not a silent no-op.
- **`mono` uses a white digit outline.** Its sign is dark, and sharing the plate's
  black outline made the digit invisible inside itself. Hence the optional
  `outline` palette key.
- **The scale is 0-100, not 0-9.** On a compressed scale 100 and 90 collapse into
  the same glyph, and the top value occupies most days and stops saying anything.
- **There is no real portrait in the repository.** Every sheet is rendered on
  `assets/demo-canvas.png`, a synthetic target with a light and a dark half:
  other people's faces and other people's rights do not belong in a public repo,
  and contrast checks out more honestly on it than on one flattering frame.

## Out of scope

The skill draws the number it is given. It ships no connectors to calendars,
fitness trackers or note vaults: without a source the person actually chose,
those would be invented requirements. `--value` accepts anything that can print
a number.

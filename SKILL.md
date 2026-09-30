---
name: tg-avatar-healthbar
description: Draws a pixel 0-100 indicator (medkit, heart, bar or ring) over an avatar image and, optionally, sets the result as the Telegram profile photo. The source can be one picture or a set of faces, one per band of the scale, so the portrait changes mood as the number drops. Use when someone wants a number they track - health, energy, goal progress, budget left, anything 0-100 - to be visible on their own avatar, when they mention a healthbar, HP bar, status ring or progress indicator on a profile picture, or when they want the avatar itself to look tired, drained or cheerful depending on that number.
---

# Telegram avatar healthbar

A 0-100 indicator drawn over an avatar: a red medkit plate with a white cross
and the number underneath. The field drains, the sign always stays whole. There
are four shapes, seven palettes and four placements.

![example](assets/example.png)

## Account access - read this before installing anything

The last step of this skill asks for access to **someone else's Telegram
account**. Say this out loud to the person before you install anything or ask
them for anything:

- `api_id`, `api_hash` and the session string **live only on the owner's
  machine**, in a file with mode `600`. They are never sent anywhere, never
  forwarded to a chat, never committed.
- **The session string is full access to their messages.** Not "access to the
  avatar": with it one reads private chats, writes as the owner, mints another
  session. Leaking it is equivalent to losing the account. If the person pasted
  it into a chat with you, it is compromised: they must revoke it in Telegram
  (Settings - Devices - Terminate all other sessions) and issue a new one.
- **`--replace` deletes** the previous photo this skill set, irreversibly. Run
  the first publish without it.
- Rendering and publishing are split across two files on purpose:
  `scripts/render.py` knows no credentials and never touches the network,
  `scripts/publish.py` knows the credentials but cannot draw.

If the person does not want a session string, that is fine: `scripts/render.py`
works on its own and they can set the finished PNG by hand in any Telegram
client in ten seconds. Publishing only exists for updating on a schedule.

Full setup, credential storage and scheduling: [reference/telegram-setup.md](reference/telegram-setup.md).

## Setup

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt   # Pillow always, telethon only for publishing
```

Check it landed: `python3 scripts/render.py --list` prints the tables.

## Workflow

Copy this checklist and tick it off. Every step closes a decision that is the
person's to make, not yours.

```
- [ ] Step 1: send the comparison sheets as images
- [ ] Step 2: show the numbers from --advise and --list
- [ ] Step 3: get an explicit choice of shape, palette, placement, source
- [ ] Step 4: decide the picture - one image, or a face set that changes per band
- [ ] Step 5: build the image and show it
- [ ] Step 6: publish, only after a separate yes
```

### Step 1: send the sheets

Send these as images, not as prose:

- `assets/palettes.png` - all seven palettes side by side, one value, one background
- `assets/shapes.png` - medkit, heart, bar, ring
- `assets/placements.png` - the four placements
- `assets/sizes.png` - how it looks at real Telegram sizes
- `assets/faces.png` - the same character across five bands, if they want the
  picture itself to react to the number

Send them as sheets, not one file at a time: the person picks by eye, comparing
things that sit next to each other. Describing the options in words instead of
showing them is a failed step.

Rebuild the sheets with `python3 scripts/make_assets.py`.

### Step 2: give numbers, not adjectives

Run both and show the output:

```bash
python3 scripts/render.py --advise   # what survives at real Telegram sizes
python3 scripts/render.py --list     # palette contrast and margin to the circle edge
```

The three recommendations that follow from those numbers, each with its reason:

1. **Format.** A square, side a multiple of 64, at least 256 px, ideally 1024 or
   more. The multiple keeps the grid cells equal so the sign is not crooked; the
   source is simply resized to the nearest multiple (1254 -> 1216, 3% lost).
2. **Sign size.** The value is encoded **twice**: by the shape and the fill level
   for recognition from afar, by the number for precision up close. At 88 px the
   digit stroke is 1.16 px against a 2.0 px readability threshold, so the number
   is not there - the shape and the level are.
3. **Placement.** Everything drawn must fit inside 95% of the inscribed circle,
   because Telegram crops avatars to a circle everywhere except the profile
   screen. The approved `bottom-left` uses 29.81 cells of the 30.4 available.

### Step 3: the person chooses

Ask explicitly and wait for an answer:

- shape: `cross` / `heart` / `bar` / `ring`
- palette: one of the seven
- placement: `bottom-left` (approved) / `bottom-right` / `bottom-center` / `top-left`
- number or not (`--no-digit` removes it)
- where the 0-100 value comes from and how often it updates
- one picture for every value, or a face set that changes with it (step 4)

**Build nothing, and publish nothing at all, until the person has said so.** If
they hesitate, render the options on *their* picture and show them again.

### Step 4: one picture, or a face set

`--avatar` takes either a single image or a **directory**. A directory is a
face set: the file name ends in the value the picture stands for, and the
picture covers everything down to the next number present.

```
faces/  face-100.png  face-80.png  face-60.png  face-40.png  face-20.png
```

Rendering `--value 63` then picks `face-80.png` (the 61-80 band) and still
draws 63 on the plate with the field filled to 63%: the picture steps, the
number and the fill stay continuous. Any count of files works - two, three,
ten - the bands are read off whatever is in the directory.

Two routes to a set: pictures the person already has (selfies, drawings,
frames of a character - the only route that keeps a real face), or a generated
character. For the generated route, what actually holds five images together
and the tested prompts for five states and four styles are in
[reference/faces.md](reference/faces.md).

**Do not promise to restyle the person's photograph.** A text-to-image model
draws from a description; it does not take a picture as input. Converting a
real photo into a painted portrait needs an image-to-image or editing model,
and this skill ships none. Say that instead of promising a conversion that
will not happen. `assets/faces-example/` is a generated character, not a
converted photo.

### Step 5: build

```bash
python3 scripts/render.py --avatar ~/photo.jpg --value 83 \
  --shape cross --palette medkit --place bottom-left --out ~/avatar-83.png

python3 scripts/render.py --avatar ~/faces/ --value 83 --out ~/avatar-83.png
```

Prints the absolute path. With a face set it also reports on stderr which band
was picked. Show the result to the person before publishing.

### Step 6: publish, after a separate yes

```bash
python3 scripts/publish.py --photo ~/avatar-83.png            # asks for confirmation
python3 scripts/publish.py --photo ~/avatar-83.png --replace  # replaces our previous photo
```

## Reference

| Path | What it is |
|---|---|
| `scripts/render.py` | renderer. Pillow, no network, no credentials. `--list`, `--advise`, `--overlay-only` |
| `scripts/publish.py` | profile photo change. telethon, credentials stay with the owner |
| `scripts/make_assets.py` | rebuilds everything under `assets/` from code |
| `assets/palettes.png` | the palette sheet - the first screen of the conversation |
| `assets/scales/` | 28 ready-made scales: every shape in every palette, transparent 1024 layer |
| `assets/manifest.json` | the same numbers machine-readable: contrast, geometry, sizes |
| `assets/faces-example/` | a generated five-face set you can render against straight away |
| `assets/faces.png` | the face sheet: the same character across the five bands |
| `reference/faces.md` | how to build a face set that looks like one person, with tested prompts |

**Where the value comes from:** the skill draws the number it is given. Pass it
with `--value 83`, or from a file with `--value $(cat ~/health)`, or from any
script that can print 0-100. For scheduled updates see
[reference/telegram-setup.md](reference/telegram-setup.md).

**Why it looks the way it does** - the measurements behind the grid, the custom
digit glyphs, the contrast thresholds and the decisions that are closed by fact
and must not be reinvented: [reference/design-notes.md](reference/design-notes.md).

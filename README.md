# tg-avatar-healthbar

**English** | [Русский](README.ru.md)

A 0-100 indicator drawn over a Telegram avatar. A red medkit plate, a white
cross, the number underneath. The red field drains, the cross always stays
whole - so that at a small size you can still tell what the thing is.

The number can mean anything: health, energy, goal progress, budget left,
percentage of a plan done.

![example](assets/example.png)

Four shapes, seven palettes, four placements:

![shapes](assets/shapes.png)
![palettes](assets/palettes.png)

And here it is at real Telegram sizes, measured on a device:

![sizes](assets/sizes.png)

## Quick start

Python 3.10+ and Pillow. Only the manual publisher requires Telethon.

```bash
git clone <this repository> tg-avatar-healthbar
cd tg-avatar-healthbar
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

python3 scripts/render.py --avatar ~/photo.jpg --value 83
# -> /Users/me/photo-hp83.png
```

That is the whole thing. The PNG is yours; drag it into any Telegram client and
you are done. Everything below is optional.

## WHOOP worker with Telegram Business

This optional Compose service publishes a health-derived number to everyone who
can see your main profile photo. It uses a dedicated bot. Keep Telethon sessions
and the separate manual publisher below away from this deployment.

**Test on a spare profile first.** Telegram can show the bot a stale or public
photo. The worker compares IDs and JPEGs, but Telegram removes whichever main
photo is current when the request reaches it. A concurrent change could delete
the wrong photo permanently. Stop the worker before editing your profile.
It leaves the public fallback alone.

### Prepare a private checkout

Use a non-root account with Docker Compose v2. Run from the repository root.

```sh
umask 077
mkdir -p avatars data out
chmod 700 avatars data out
cp -n .env.example .env
chmod 600 .env
id -u
id -g
```

Set `APP_UID` and `APP_GID` in `.env` to those numbers. This account must own
the directories and files. Place the original in `avatars/avatar.jpg` or point
`AVATAR_PATH` at a face directory under `avatars/`. Compose mounts the images
and `.env` read-only. Keep `data/` private and persistent for tokens, publication
history, pending photo and pause markers. Preview goes to `out/preview.jpg`.
Root on the host can access these files.

1. Register an app in the [WHOOP developer dashboard](https://developer.whoop.com/).
   Enable `read:cycles`, `read:recovery` and offline access. Set the client ID,
   secret and exact registered [OAuth redirect URI](https://developer.whoop.com/docs/developing/oauth/)
   in `.env`. Use an HTTPS page you control, without query logging, analytics or
   third-party assets. WHOOP acceptance of localhost redirects is unconfirmed.
2. Create a dedicated bot in @BotFather, enable Business Mode, set `TG_BOT_TOKEN`
   and your numeric `TG_OWNER_USER_ID`. Restrict accessible chats in Telegram and
   grant only profile photo editing (`can_edit_profile_photo`). Avoid webhooks
   and other pollers. Discovery can acknowledge earlier bot events.
3. The process environment overrides file values. To use `WHOOP_CLIENT_ID_FILE`,
   `WHOOP_CLIENT_SECRET_FILE` or `TG_BOT_TOKEN_FILE`, remove the matching direct
   key entirely and mount the secret file read-only in Compose at that path.
   Recreate after edits with `docker compose up -d --force-recreate`.

### Authorize and activate

```sh
docker compose up -d --build
docker compose exec app python main.py auth
docker compose exec app python main.py connect
docker compose exec app python main.py status
docker compose exec app python main.py preview
```

Open the auth link privately and paste the entire final browser URL at the
hidden prompt. Keep this URL secret.
During `connect`, link the bot in Telegram Business. Retry if the event was missed,
or set `TG_BUSINESS_CONNECTION_ID`, recreate and run `connect` again. Each
connection attempt pauses publication. Only `status` prints live metrics.
Inspect the preview and current profile before allowing a live update.

```sh
docker compose exec app python main.py resume
```

Type `RESUME` to publish immediately. First activation adds a photo. On the test
profile use `docker compose exec app python main.py run --force` and verify that
the previous HP disappears, the older gallery stays intact and the bot sees the
main photo consistently. Change the test photo manually and confirm the next
forced run pauses without removing it. Leave automation off if any check fails.

### Scheduling and recovery

The worker checks immediately and every 15 minutes, skipping missed ticks.
Dynamic HP rounds `Recovery × (1 − weight × min(1, Strain / max)^exponent)`
within the configured bounds. Missing current-cycle scores skip a pass.
Use `HP_MODE=recovery` for Recovery alone. By default both 60 minutes and a
5-point change since publication are required. A new scored cycle or `run --force`
bypasses both checks. Use `run` for a normal pass. Concurrent commands fail
fast while the state lock is held.

Stop with `docker compose stop`. Starting again preserves state. Repeat `auth`
for revoked WHOOP access and `connect` for Telegram permission or binding changes.
For a known previous HP the worker removes it before uploading, so an older photo
or empty profile may remain visible after a failure. Check `status`, the gallery
and permissions, and wait out rate limits. Shutdown interrupts retry waits.
Inspect `data/pending.jpg` privately before confirming `resume` for an interrupted
publication. Recovery uses the saved JPEG and HP even if WHOOP is offline.
It never repeats removal. A matching new photo can complete the journal without
another upload. If the original upload was uncertain and the baseline still
matches, confirming authorizes another upload, with a risk of duplicates.

A conflicting photo, damaged journal or changed binding keeps the worker paused.
If the conflict persists and you want to abandon the interrupted operation, run
`docker compose down`, archive the **entire** private `data/` outside the
checkout and create an empty `data/` with mode 0700. Respect existing rate
limits before starting fresh. Repeat setup and inspect the gallery before first
activation. This leaves the old photos untouched. Never edit individual journal
files. The manual script uses independent history.

## Safety - read this before publishing, not after

This repository contains a script that changes a Telegram profile photo, which
requires access to the account. Four points before you install anything.

**1. The credentials stay with you.** `api_id`, `api_hash` and the session string
live on your machine, in a file with mode `600`. They are never sent anywhere,
never uploaded to a service, never committed. Neither the author of this
repository nor the agent setting it up for you ever receives them.

**2. The session string is full access to your messages.** Not "access to the
avatar". With it one reads your private chats, writes as you, mints new
sessions. Leaking it is equivalent to losing the account. Do not show it to
anyone, do not paste it into a chat, do not put it in a cloud note. If it has
been exposed, revoke the sessions immediately - Telegram, Settings, Devices,
Terminate all other sessions - and issue a new one.

**3. `.gitignore` must keep covering the secrets.** It already covers
`*.session`, `session_string`, `.env` and `credentials*`. Do not delete those
lines and do not force such files past them with `git add -f`.

**4. Changing the profile photo acts as you.** The `--replace` flag DELETES the
previous photo this script set from your profile gallery, irreversibly. Run the
first publish without `--replace` and look at what you got.

Rendering and publishing are split across two files on purpose:

| File | Network | Credentials |
|---|---|---|
| `scripts/render.py` | no | no |
| `scripts/publish.py` | yes | yes |

An image can be built, reviewed and thrown away without ever touching the
account. Publishing is not required at all: a finished PNG goes up by hand in
ten seconds. The publish script exists for people who want the avatar updated on
a schedule.

Full setup: [reference/telegram-setup.md](reference/telegram-setup.md).

## Usage

```bash
# 1. see the options and the numbers behind them
python3 scripts/render.py --list      # shapes, palettes, contrast, margin to the circle edge
python3 scripts/render.py --advise    # what survives at real Telegram sizes

# 2. build
python3 scripts/render.py --avatar ~/photo.jpg --value 83

# with a chosen style
python3 scripts/render.py --avatar ~/photo.jpg --value 41 \
  --shape heart --palette ice --place bottom-right --out ~/ava.png

# just the transparent indicator layer, to composite yourself
python3 scripts/render.py --overlay-only --shape ring --palette mono --value 65 --side 1024

# 3. publish (optional; read the safety section first)
python3 scripts/publish.py --login                       # once, creates the session string
python3 scripts/publish.py --photo ~/ava.png             # asks for confirmation
python3 scripts/publish.py --photo ~/ava.png --replace   # replaces our previous photo
```

A `.jpg` extension on `--out` writes JPEG instead of PNG, which is an order of
magnitude smaller at the same appearance: on a 2048 px render, 121 KB against
2.4 MB.

### Options

| Flag | Values | Default |
|---|---|---|
| `--avatar` | path to PNG/JPG, or a directory holding a face set | required unless `--overlay-only` |
| `--value` | 0-100 | required |
| `--shape` | `cross`, `heart`, `bar`, `ring` | `cross` |
| `--palette` | `medkit`, `medkit-hi`, `emerald`, `amber`, `ice`, `violet`, `mono` | `medkit` |
| `--place` | `bottom-left`, `bottom-right`, `bottom-center`, `top-left` | `bottom-left`, and `bottom-center` for `bar` and `ring` |
| `--no-digit` | flag | number is drawn |
| `--out` | output path | next to the source, `<name>-hp<value>.png` |
| `--overlay-only` | flag | renders the transparent layer only |
| `--side` | canvas side for `--overlay-only` | `1024` |
| `--list` | flag | prints shapes, palettes, contrast, geometry |
| `--advise` | flag | prints the readability table for Telegram sizes |

`bar` and `ring` accept only `bottom-center`; any other placement is an error
with the list of valid values, not a silent fallback.

## Faces: letting the picture react too

By default the picture stays put and only the indicator moves. Point `--avatar`
at a **directory** instead and the picture moves with the number:

```
faces/  face-100.png  face-80.png  face-60.png  face-40.png  face-20.png
```

```bash
python3 scripts/render.py --avatar assets/faces-example/ --value 63
# face set: 5 bands in assets/faces-example, value 63 -> face-80.png
# -> /path/to/faces-example-hp63.png
```

![faces](assets/faces.png)

The file name is the value the picture stands for, and the picture covers
everything down to the next number present in the set. With the five files
above, `face-80.png` runs from 61 to 80. The picture changes in steps while the
number and the fill stay continuous, so 63 gets the 80 face with 63 on the
plate and the field filled to 63%.

Any count of files works. Two pictures, three, ten - the bands are read off
whatever is in the directory. Outside the outermost numbers the nearest picture
is kept, so a set that stops at 20 still renders a 3. A single `--avatar
photo.jpg` behaves exactly as it always did.

### Where the faces come from

Either you already have them - five selfies, five drawings, five frames of a
character - or you generate them from a text description.

**What this repository cannot do: restyle your photograph.** Turning a real
photo into a painted portrait is image-to-image work, and no model ships here.
A text-to-image generator draws from a description; it does not take your face
as input. So the generated route produces *a character*, not *you in a new
style*. Said plainly because the difference matters before you spend an hour on
it.

`assets/faces-example/` is such a generated character - five states of one
invented man, made locally with Flux.1-dev, one seed, one style sentence. It is
there so the mode can be tried the minute you clone the repo, and it keeps the
rule this repository started with: no real person's face in a public repo.

The prompt recipe that actually held a set together - what to freeze, what to
move, tested wording for five states and four styles, and the two failures that
shaped it: [reference/faces.md](reference/faces.md).

## What is in assets

Everything under `assets/` is generated by code (`python3 scripts/make_assets.py`).
Nothing there is drawn by hand.

- `palettes.png`, `shapes.png`, `placements.png`, `values.png`, `sizes.png` -
  comparison sheets: the options side by side, in one image, with the numbers in
  the caption;
- `scales/` - 28 ready-made scales, every shape in every palette, a transparent
  1024x1024 layer. Composite them with anything, including an image editor;
- `manifest.json` - the same numbers machine-readable: colours, contrast,
  geometry, Telegram sizes;
- `demo-canvas.png` - the synthetic target background with a light and a dark
  half. There is deliberately no real portrait in this repository: other
  people's faces and other people's rights do not belong in a public repo;
- `faces-example/` - a five-face set of an invented character, generated
  locally, and `faces.png` - the sheet built from it.

## How it works

The indicator is drawn on a logical 64x64 grid and scaled to the canvas side
without smoothing: one cell is `side / 64`. That is why the side is rounded to a
multiple of 64 - otherwise the cells come out at different widths and the cross
goes crooked.

The digits are custom 5x7 glyphs with right angles only, no TTF. PressStart2P
was thrown out after the fact: it distinguishes digits by bevelled corners, and
83 read as 93 at full size, with no downscaling at all. A bevel is the first
thing to die on a resize and on a quick glance. Each digit carries a closed
outline: without it the digit drops to 1.68:1 on the light parts of a portrait.

The value is encoded twice. The shape of the sign and the fill level work at
every size, down to 88 px. The number only reads up close: its stroke at 88 px
is 1.16 physical pixels against a readability threshold of 2.0. That is a
measurement, not an estimate - `python3 scripts/render.py --advise` prints the
whole table.

Everything drawn fits inside 95% of the inscribed circle, because Telegram crops
avatars to a circle everywhere except the profile screen.

The full set of measurements and the decisions that are closed by fact:
[reference/design-notes.md](reference/design-notes.md).

## Using it as an agent skill

The repository is also an Agent Skill: `SKILL.md` carries the frontmatter and
the workflow an agent should follow - show the sheets, give numbers, wait for an
explicit choice, build, and only then ask about publishing. Drop the directory
into `~/.claude/skills/` (personal) or `.claude/skills/` (project).

## License

MIT, see [LICENSE](LICENSE).

# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.0] - 2026-10-01

The picture can now react to the number, not just the indicator on top of it.

### Added

- **Face sets.** `--avatar` accepts a directory as well as a file. The file
  name ends in the value the picture stands for (`face-100.png`, `face-80.png`,
  ...) and the picture covers everything down to the next number present in the
  set. Any count of files works: the bands are read off the directory, nothing
  about "five faces" is hard-coded. Outside the outermost numbers the nearest
  picture is kept. The band is resolved from the same value that is drawn on
  the plate, so the picture can never contradict the number beside it. The
  chosen band is reported on stderr; stdout still carries only the output path.
- `assets/faces-example/` - a five-state set of an invented character,
  generated locally with Flux.1-dev, so the mode can be tried straight after a
  clone. No real person's face enters the repository.
- `assets/faces.png` - the face sheet, built by `make_assets.py` through the
  same band resolver the renderer uses, so it cannot drift from what would
  actually be rendered.
- `reference/faces.md` - how to build a set that reads as one person: what to
  freeze, what to move, the verified prompt blocks for five states and four
  styles, the three prompt failures behind them, and measured generation cost.

### Documented, because it limits what can be promised

- A text-to-image model **cannot restyle an existing photograph**. It draws
  from a description and does not take a face as input, so the generated route
  produces a character, not the owner in a new style. Converting a real photo
  needs an image-to-image or editing model, and none ships here. `SKILL.md`,
  both READMEs and `reference/faces.md` all say so rather than implying a
  conversion that will not happen.
- At 88 px an expression is not readable at all - what reads is the picture
  going from warm to grey. Measured by rendering the shipped set at real
  Telegram sizes. State therefore belongs in the colour, not in the mimicry.

### Unchanged

- `--avatar <single file>` behaves exactly as before, down to the default
  output name.

## [0.1.0] - 2026-09-30

First public shape of the skill.

### Added

- `scripts/render.py` - standalone renderer. Four shapes (`cross`, `heart`,
  `bar`, `ring`), seven palettes, four placements, values 0-100, optional digit,
  transparent-layer mode via `--overlay-only`. No network, no credentials.
- `scripts/publish.py` - Telegram profile photo change over telethon, with a
  180 s timeout, a confirmation prompt and `--replace` that deletes only the
  photo this tool set previously.
- `scripts/make_assets.py` - rebuilds every file under `assets/` from code:
  five comparison sheets, 28 ready-made scales, the synthetic demo canvas and
  `manifest.json`.
- `SKILL.md` - Agent Skill frontmatter and the workflow an agent must follow.
- `reference/design-notes.md` - the measurements behind the geometry, the custom
  digit glyphs and the contrast thresholds.
- `reference/telegram-setup.md` - credential handling, first login, scheduling
  and revocation.
- `README.md` and `README.ru.md` - English and Russian documentation.

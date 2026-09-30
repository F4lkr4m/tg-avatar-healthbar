# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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

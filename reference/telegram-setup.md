# Telegram setup and publishing

Everything needed to let `scripts/publish.py` change a profile photo, and the
reasons the credentials are handled the way they are.

## Contents

- Do you need this at all
- What the session string actually is
- Getting api_id and api_hash
- Creating and storing the session string
- Publishing
- Updating on a schedule
- Revoking access
- Troubleshooting

## Do you need this at all

Probably not. `scripts/render.py` produces a finished PNG without any
credentials, and setting a profile photo by hand in a Telegram client takes ten
seconds. `scripts/publish.py` exists for one case only: updating the avatar
automatically, on a schedule, without a human in the loop.

Rendering and publishing are separate files on purpose. `render.py` knows no
credentials and never opens a socket; `publish.py` knows the credentials and
cannot draw. An image can be built, reviewed and thrown away without ever
touching the account.

## What the session string actually is

A Telegram session string is **full access to the account**. Not "access to the
avatar". Whoever holds it can read private chats, send messages as the owner and
mint further sessions. Treat it exactly like the account password:

- it never leaves the owner's machine;
- it is never pasted into a chat, an issue, a note-taking app or an agent prompt;
- it is never committed. `.gitignore` already covers `*.session`,
  `session_string`, `.env` and `credentials*`. Do not remove those lines and do
  not force files past them with `git add -f`.

If the string has been exposed anywhere, revoke it before doing anything else -
see [Revoking access](#revoking-access).

## Getting api_id and api_hash

1. Open <https://my.telegram.org> and log in with the account's phone number.
2. Go to **API development tools** and create an application.
3. Copy `api_id` and `api_hash`. These identify the application, not the session;
   they are still secrets, but on their own they cannot read anything.

## Creating and storing the session string

```bash
pip install telethon
python3 scripts/publish.py --login
```

The command asks for `api_id`, `api_hash`, the phone number, the login code
Telegram sends and the 2FA password, then prints the session string and the
exact commands to store it. The default location is
`~/.config/tg-avatar-healthbar/credentials.env`:

```bash
mkdir -p ~/.config/tg-avatar-healthbar
umask 077
cat > ~/.config/tg-avatar-healthbar/credentials.env <<'EOF'
TG_API_ID=...
TG_API_HASH=...
TG_SESSION_STRING=...
EOF
chmod 600 ~/.config/tg-avatar-healthbar/credentials.env
```

Credentials are resolved in this order:

1. environment variables `TG_API_ID`, `TG_API_HASH`, `TG_SESSION_STRING`;
2. the `--config` file, `KEY=VALUE` per line.

If the config file is readable by anyone but its owner, `publish.py` prints a
warning to stderr and tells you to `chmod 600`.

## Publishing

```bash
python3 scripts/publish.py --photo ~/avatar-83.png            # asks for confirmation
python3 scripts/publish.py --photo ~/avatar-83.png --replace  # deletes our previous photo
python3 scripts/publish.py --photo ~/avatar-83.png --yes      # no prompt, for cron
```

Without `--yes` the command prints the warning and waits for `y`.

**What `--replace` does.** Telegram does not replace a profile photo, it appends
a new one to the profile gallery. On an hourly update the gallery swells by a
hundred identical shots in a week. With `--replace` the previous photo **this
tool set** is deleted, and only it: its id is remembered locally in
`~/.local/state/tg-avatar-healthbar/photo-id`, so older and unrelated personal
photos are never touched. The deletion is irreversible, so run the first publish
without the flag and look at the result.

## Updating on a schedule

Wrap the two commands in a script and drive it from cron or launchd:

```bash
#!/bin/bash
set -euo pipefail
value=$(cat ~/health)                       # any source that prints 0-100
python3 scripts/render.py --avatar ~/photo.jpg --value "$value" --out /tmp/avatar.png
python3 scripts/publish.py --photo /tmp/avatar.png --replace --yes
```

`publish.py` carries a 180 second timeout (`--timeout` to change it). It is not
decoration: telethon can hang on a reconnect for hours, and then the next
scheduled run never starts. On timeout the attempt is dropped without writing a
success marker, so the next run simply retries.

## Revoking access

In any Telegram client: **Settings - Devices - Terminate all other sessions**.
That invalidates every session string, including this one. Then run
`python3 scripts/publish.py --login` again to issue a fresh one.

## Troubleshooting

| Message | Meaning |
|---|---|
| `missing credentials: ...` | neither the environment nor `--config` had the keys. The message lists which ones and where to put them. |
| `telethon is missing. Install it: pip install telethon` | rendering works without telethon, publishing does not. |
| `warning: ... is readable by more than its owner` | run `chmod 600` on the config file. |
| `Telegram did not answer in 180 s - attempt dropped.` | the timeout fired. Nothing was recorded, the next run retries. |
| `no such file: ...` | the `--photo` path does not exist. Build the image first. |

Credentials and the presence of telethon are checked before the event loop
starts, so these arrive as one clear line instead of an async traceback.

#!/usr/bin/env python3
"""Change the Telegram profile photo. SEPARATE from the renderer, deliberately.

    WARNING. This file acts AS THE ACCOUNT OWNER.
    The session string it uses is full access to the owner's messages.
    It lives only on the owner's machine, is never sent anywhere and never
    reaches the repository: see .gitignore and the Safety section of README.md.
    With --replace the previous profile photo is DELETED irreversibly.

The renderer (render.py) knows no credentials and never touches the network.
The publisher knows the credentials and touches the network, but cannot draw.
The split exists so an image can be built, reviewed and thrown away without
ever touching the account.

Install:
    pip install telethon

First login (once, by hand, on your own machine):
    python3 scripts/publish.py --login
    # asks for api_id, api_hash, phone, the Telegram code and the 2FA password,
    # then prints the session string and where to put it

Normal run:
    python3 scripts/publish.py --photo avatar-hp83.png --replace

Credentials are resolved in this order:
  1. environment variables TG_API_ID, TG_API_HASH, TG_SESSION_STRING;
  2. the --config file (default ~/.config/tg-avatar-healthbar/credentials.env)
     in KEY=VALUE format, mode 600.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

CONFIG = Path(os.path.expanduser("~/.config/tg-avatar-healthbar/credentials.env"))
STATE = Path(os.path.expanduser("~/.local/state/tg-avatar-healthbar/photo-id"))
TIMEOUT = 180  # seconds. Mandatory: telethon can hang on a reconnect for hours,
               # and then the next scheduled run never starts.

WARNING = """\
WARNING: this acts as the account owner.
The session string is full access to your messages. Do not show it to anyone,
do not put it in a repository, do not paste it to an agent in chat.
"""


def load_credentials(config: Path) -> dict[str, str]:
    creds = {k: os.environ[k] for k in ("TG_API_ID", "TG_API_HASH", "TG_SESSION_STRING")
             if os.environ.get(k)}
    if config.exists():
        mode = config.stat().st_mode & 0o077
        if mode:
            print(f"warning: {config} is readable by more than its owner, "
                  f"run chmod 600", file=sys.stderr)
        for line in config.read_text().splitlines():
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                creds.setdefault(k.strip(), v.strip())
    return creds


def require(creds: dict[str, str], *keys: str) -> list[str]:
    missing = [k for k in keys if not creds.get(k)]
    if missing:
        raise SystemExit(
            f"missing credentials: {', '.join(missing)}.\n"
            f"Put them in {CONFIG} (chmod 600) or in environment variables.\n"
            f"Get api_id/api_hash: https://my.telegram.org -> API development tools.\n"
            f"Create a session string: python3 scripts/publish.py --login")
    return [creds[k] for k in keys]


async def do_login() -> None:
    TelegramClient, _, _, StringSession = telethon()

    print(WARNING)
    api_id = input("api_id: ").strip()
    api_hash = input("api_hash: ").strip()
    async with TelegramClient(StringSession(), int(api_id), api_hash) as client:
        me = await client.get_me()
        session = client.session.save()
    print("\nLogged in as:", me.username or me.id)
    print("\nSession string (this is your account password, store it like one):\n")
    print(session)
    print(f"""
Store it like this:

    mkdir -p {CONFIG.parent}
    umask 077
    cat > {CONFIG} <<'EOF'
TG_API_ID={api_id}
TG_API_HASH={api_hash}
TG_SESSION_STRING=<the string above>
EOF
    chmod 600 {CONFIG}
""")


def telethon():
    """Import with a readable error: without telethon there is no publishing."""
    try:
        import telethon  # noqa: F401
        from telethon import TelegramClient, functions, types
        from telethon.sessions import StringSession
    except ImportError:
        raise SystemExit("telethon is missing. Install it: pip install telethon")
    return TelegramClient, functions, types, StringSession


async def do_publish(photo: Path, creds: dict[str, str], replace: bool,
                     state: Path) -> None:
    api_id, api_hash, session = require(creds, "TG_API_ID", "TG_API_HASH",
                                        "TG_SESSION_STRING")
    TelegramClient, functions, types, StringSession = telethon()
    client = TelegramClient(StringSession(session), int(api_id), api_hash)
    await client.start()
    try:
        uploaded = await client.upload_file(str(photo))
        res = await client(functions.photos.UploadProfilePhotoRequest(file=uploaded))
        new_id = res.photo.id
        me = await client.get_me()
        print(f"set for {me.username or me.id}, photo id {new_id}")

        # Telegram does not replace the photo, it appends a new one to the
        # profile gallery. On an hourly update the gallery swells by a hundred
        # identical shots in a week, so the previous OUR photo is deleted - and
        # only it: the id is kept locally, other and older personal photos are
        # never touched.
        old = None
        if replace and state.exists():
            raw = state.read_text().strip()
            old = int(raw) if raw.isdigit() else None
        if old and old != new_id:
            photos = await client(functions.photos.GetUserPhotosRequest(
                user_id="me", offset=0, max_id=0, limit=50))
            target = [p for p in photos.photos if p.id == old]
            if target:
                await client(functions.photos.DeletePhotosRequest(id=[
                    types.InputPhoto(id=p.id, access_hash=p.access_hash,
                                     file_reference=p.file_reference)
                    for p in target]))
                print("deleted previous photo", old)
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(str(new_id))
    finally:
        await client.disconnect()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--photo", type=Path, help="a finished PNG/JPG from render.py")
    ap.add_argument("--login", action="store_true",
                    help="one-off login, prints the session string")
    ap.add_argument("--config", type=Path, default=CONFIG)
    ap.add_argument("--state", type=Path, default=STATE,
                    help="where to remember the id of the previous photo")
    ap.add_argument("--replace", action="store_true",
                    help="DELETE the previous photo we set from the profile gallery")
    ap.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    ap.add_argument("--timeout", type=int, default=TIMEOUT)
    args = ap.parse_args()

    if args.login:
        asyncio.run(do_login())
        return

    if not args.photo:
        ap.error("--photo path-to-image is required (or --login)")
    if not args.photo.exists():
        raise SystemExit(f"no such file: {args.photo}")

    # Credentials and telethon are checked BEFORE the event loop: a SystemExit
    # raised inside a coroutine prints a traceback instead of one clear line.
    creds = load_credentials(args.config)
    require(creds, "TG_API_ID", "TG_API_HASH", "TG_SESSION_STRING")
    telethon()

    if not args.yes:
        print(WARNING)
        what = "set the profile photo"
        if args.replace:
            what += " and DELETE the previous photo we set"
        if input(f"{what}? [y/N] ").strip().lower() not in ("y", "yes"):
            raise SystemExit("cancelled")

    try:
        asyncio.run(asyncio.wait_for(
            do_publish(args.photo, creds, args.replace, args.state), args.timeout))
    except asyncio.TimeoutError:
        raise SystemExit(f"Telegram did not answer in {args.timeout} s - attempt dropped. "
                         f"No success marker was written, the next run will retry.")


if __name__ == "__main__":
    main()

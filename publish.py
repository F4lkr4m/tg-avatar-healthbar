#!/usr/bin/env python3
"""Смена фото профиля Telegram. ОТДЕЛЬНО от рендера - это не случайность.

    ВНИМАНИЕ. Этот файл работает ОТ ЛИЦА ВЛАДЕЛЬЦА АККАУНТА.
    Строка сессии, которую он использует, - это полный доступ к переписке.
    Она живёт только на машине владельца, никуда не отправляется и в
    репозиторий не попадает: см. .gitignore и раздел «Безопасность» в README.
    Старое фото профиля при --replace УДАЛЯЕТСЯ безвозвратно.

Рендер (render.py) не знает ни одного ключа и не ходит в сеть. Публикация
знает ключи и ходит в сеть, но не умеет рисовать. Разделение нужно, чтобы
картинку можно было собрать, посмотреть и выбросить, ни разу не тронув аккаунт.

Установка:
    pip install telethon

Первый вход (один раз, руками, на своей машине):
    python3 publish.py --login
    # запросит api_id, api_hash, телефон, код из Telegram и пароль 2FA,
    # напечатает строку сессии и подскажет, куда её положить

Обычный прогон:
    python3 publish.py --photo avatar-hp83.png --replace

Ключи берутся в таком порядке:
  1. переменные окружения TG_API_ID, TG_API_HASH, TG_SESSION_STRING;
  2. файл --config (по умолчанию ~/.config/tg-avatar-healthbar/credentials.env)
     в формате KEY=VALUE, права 600.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

CONFIG = Path(os.path.expanduser("~/.config/tg-avatar-healthbar/credentials.env"))
STATE = Path(os.path.expanduser("~/.local/state/tg-avatar-healthbar/photo-id"))
TIMEOUT = 180  # секунд. Обязателен: telethon умеет висеть на переподключении
               # часами, и тогда следующий прогон по расписанию не стартует.

WARNING = """\
ВНИМАНИЕ: это действие от лица владельца аккаунта.
Строка сессии = полный доступ к переписке. Не показывайте её никому,
не кладите в репозиторий, не передавайте агенту в чат.
"""


def load_credentials(config: Path) -> dict[str, str]:
    creds = {k: os.environ[k] for k in ("TG_API_ID", "TG_API_HASH", "TG_SESSION_STRING")
             if os.environ.get(k)}
    if config.exists():
        mode = config.stat().st_mode & 0o077
        if mode:
            print(f"предупреждение: {config} читается не только владельцем, "
                  f"сделайте chmod 600", file=sys.stderr)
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
            f"не хватает ключей: {', '.join(missing)}.\n"
            f"Положите их в {CONFIG} (chmod 600) или в переменные окружения.\n"
            f"Получить api_id/api_hash: https://my.telegram.org -> API development tools.\n"
            f"Строку сессии сделать: python3 publish.py --login")
    return [creds[k] for k in keys]


async def do_login() -> None:
    TelegramClient, _, _, StringSession = telethon()

    print(WARNING)
    api_id = input("api_id: ").strip()
    api_hash = input("api_hash: ").strip()
    async with TelegramClient(StringSession(), int(api_id), api_hash) as client:
        me = await client.get_me()
        session = client.session.save()
    print("\nВошли как:", me.username or me.id)
    print("\nСтрока сессии (это пароль от аккаунта, храните как пароль):\n")
    print(session)
    print(f"""
Положить так:

    mkdir -p {CONFIG.parent}
    umask 077
    cat > {CONFIG} <<'EOF'
TG_API_ID={api_id}
TG_API_HASH={api_hash}
TG_SESSION_STRING=<строка выше>
EOF
    chmod 600 {CONFIG}
""")


def telethon():
    """Импорт с понятной ошибкой: без telethon публикация невозможна."""
    try:
        import telethon  # noqa: F401
        from telethon import TelegramClient, functions, types
        from telethon.sessions import StringSession
    except ImportError:
        raise SystemExit("нет telethon. Поставьте: pip install telethon")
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
        print(f"поставлено у {me.username or me.id}, id фото {new_id}")

        # Telegram не заменяет фото, а добавляет новое в галерею профиля. При
        # обновлении раз в час галерея за неделю распухнет на сотню одинаковых
        # снимков, поэтому предыдущее НАШЕ фото удаляется - и только оно:
        # id хранится локально, чужие и старые личные фото не трогаются.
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
                print("удалено прошлое фото", old)
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(str(new_id))
    finally:
        await client.disconnect()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--photo", type=Path, help="готовый PNG/JPG от render.py")
    ap.add_argument("--login", action="store_true", help="разовый вход, печатает строку сессии")
    ap.add_argument("--config", type=Path, default=CONFIG)
    ap.add_argument("--state", type=Path, default=STATE,
                    help="где помнить id прошлого фото")
    ap.add_argument("--replace", action="store_true",
                    help="УДАЛИТЬ прошлое поставленное нами фото из галереи профиля")
    ap.add_argument("--yes", action="store_true", help="не спрашивать подтверждения")
    ap.add_argument("--timeout", type=int, default=TIMEOUT)
    args = ap.parse_args()

    if args.login:
        asyncio.run(do_login())
        return

    if not args.photo:
        ap.error("нужно --photo путь к картинке (или --login)")
    if not args.photo.exists():
        raise SystemExit(f"нет такого файла: {args.photo}")

    # Ключи и telethon проверяются ДО цикла событий: SystemExit изнутри
    # корутины печатает трассировку вместо короткой понятной строки.
    creds = load_credentials(args.config)
    require(creds, "TG_API_ID", "TG_API_HASH", "TG_SESSION_STRING")
    telethon()

    if not args.yes:
        print(WARNING)
        what = "поставить фото профиля"
        if args.replace:
            what += " и УДАЛИТЬ прошлое поставленное нами фото"
        if input(f"{what}? [y/N] ").strip().lower() not in ("y", "yes", "д", "да"):
            raise SystemExit("отменено")

    try:
        asyncio.run(asyncio.wait_for(
            do_publish(args.photo, creds, args.replace, args.state), args.timeout))
    except asyncio.TimeoutError:
        raise SystemExit(f"Telegram не ответил за {args.timeout} с - попытка брошена. "
                         f"Отметки об успехе нет, следующий прогон повторит.")


if __name__ == "__main__":
    main()

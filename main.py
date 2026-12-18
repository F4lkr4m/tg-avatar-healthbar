"""Single-owner WHOOP avatar worker and interactive controls."""

import argparse
import getpass
import logging
import signal
import sys
import threading
import time
import warnings
from datetime import datetime

import httpx

from health.avatar import AvatarError, preview
from health.config import ConfigError, Settings
from health.publish import CHANGED, Publisher, PublishError
from health.store import Store, StoreError
from health.telegram import Bot, TelegramError
from health.whoop import AuthorizationRequired, DataUnavailable, Whoop, WhoopError

log = logging.getLogger("worker")


def schedule(work, interval, stop, clock=time.monotonic):
    deadline = clock()
    while not stop.is_set():
        work()
        now = clock()
        deadline += (1 + (now - deadline) // interval) * interval
        if stop.wait(deadline - now):
            break


def authorize(whoop):
    print("Open on a trusted device:", whoop.authorization_url())
    with warnings.catch_warnings():
        # getpass otherwise falls back to echoing the authorization code.
        warnings.simplefilter("error", getpass.GetPassWarning)
        callback = getpass.getpass("Paste the full redirected URL (hidden): ")
    whoop.authorize(callback.strip())
    return "WHOOP authorized"


class Stopping(Exception):
    """Stop between requests while preserving the last durable journal phase."""


def execute(settings, store, args, stop):
    def before_request(request):
        if stop.is_set():
            raise Stopping

    def sleep(delay):
        if stop.wait(delay):
            raise Stopping

    command = args.command
    if command in ("auth", "resume") and not sys.stdin.isatty():
        raise ConfigError("Interactive terminal required")
    with (
        store.lock(),
        httpx.Client(
            trust_env=False, event_hooks={"request": [before_request]}
        ) as client,
    ):
        whoop = Whoop(settings, store, client, sleep=sleep)
        bot = Bot(settings, store, client, sleep=sleep)
        publisher = Publisher(settings, store, bot, sleep=sleep)
        if command == "auth":
            return authorize(whoop)
        if command == "connect":
            publisher.pause()
            bot.connect()
            return "Telegram connected, paused until resume"
        if command == "resume":
            if (
                input("Allow replacing the current profile photo now? Type RESUME: ")
                != "RESUME"
            ):
                raise ConfigError("Cancelled")
            return publisher.resume(whoop.sample)
        if command == "preview":
            return str(preview(settings, whoop.sample().hp))
        if command == "status":
            print(datetime.now(settings.timezone).isoformat(timespec="seconds"))
            reason = publisher.reason()
            if reason:
                print(reason)
            sample = whoop.sample()
            metrics = f"Cycle {sample.cycle} | Recovery {sample.recovery} | Strain {sample.strain} | HP {sample.hp}"
            if reason:
                return metrics
            decision = publisher.reason(sample) or "eligible pending Telegram checks"
            return f"{metrics}\n{decision}"

        reason = publisher.reason()
        if reason == CHANGED:
            publisher.pause()
        if reason:
            return reason
        return publisher.publish(whoop.sample(), force=args.force)


def run_once(settings, store, args, stop):
    try:
        return 0, execute(settings, store, args, stop)
    except Stopping:
        return 0, "Stopping"
    except AuthorizationRequired:
        return 1, "WHOOP authorization required, run auth"
    except DataUnavailable as error:
        return int(args.command in ("preview", "resume")), str(error)
    except (
        ConfigError,
        AvatarError,
        PublishError,
        StoreError,
        TelegramError,
        WhoopError,
    ) as error:
        return 1, str(error)
    except Exception:  # noqa: BLE001 - redact all third-party failures at the CLI boundary
        # Raw transport errors can contain credentials in URLs.
        return 1, "Command failed, check configuration and state"


def start(settings, store, args):
    stop = threading.Event()

    def tick():
        code, message = run_once(settings, store, args, stop)
        log.log(logging.ERROR if code else logging.INFO, message)

    previous = signal.signal(signal.SIGTERM, lambda *_: stop.set())
    try:
        schedule(tick, settings.poll_interval_minutes * 60, stop)
    finally:
        signal.signal(signal.SIGTERM, previous)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.set_defaults(command="start", force=False)
    commands = parser.add_subparsers()
    for command in ("start", "auth", "connect", "status", "preview", "resume", "run"):
        sub = commands.add_parser(command, allow_abbrev=False)
        sub.set_defaults(command=command)
        if command == "run":
            sub.add_argument(
                "--force", action="store_true", help="bypass interval and HP threshold"
            )
    args = parser.parse_args(argv)
    logging.basicConfig(format="%(levelname)s %(message)s")
    for library in ("httpx", "httpcore"):
        logging.getLogger(library).setLevel(logging.CRITICAL)
    try:
        settings = Settings.load()
        if (
            not time.get_clock_info("monotonic").resolution
            <= settings.poll_interval_minutes * 60
            <= threading.TIMEOUT_MAX
        ):
            raise ConfigError("POLL_INTERVAL_MINUTES outside timer range")
        store = Store(settings.data_dir)
    except (ConfigError, StoreError) as error:
        print(error, file=sys.stderr)
        return 1
    log.setLevel(settings.log_level)
    if args.command == "start":
        start(settings, store, args)
        return 0
    code, message = run_once(settings, store, args, threading.Event())
    print(message, file=sys.stderr if code else sys.stdout)
    return code


if __name__ == "__main__":
    sys.exit(main())

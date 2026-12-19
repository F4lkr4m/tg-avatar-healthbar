"""One publication under the caller's Store.lock(). Never replay a removal."""

import hashlib
import json
import time

from health import avatar
from health.config import Settings
from health.store import Store
from health.telegram import Bot, Denied, Photo, SafeRetry, TelegramError, wait_remaining
from health.whoop import Sample

CHANGED = "Telegram connection changed; run connect"


class PublishError(RuntimeError):
    pass


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _key(photo: Photo | None):
    if photo is None:
        return None
    avatar.decode(photo.data)
    return [photo.id, _digest(photo.data)]


def _new_id(photo: Photo, journal) -> bool:
    # A stale read can show the removed avatar even after seeing the one
    # underneath it. Both IDs predate the upload, including on --force.
    return all(
        not old or photo.id != old[0]
        for old in (journal["target"], journal["baseline"])
    )


HISTORY = (
    "photo-id",
    "photo-hash",
    "last-hp",
    "last-cycle",
    "last-published",
    "last-connection",
)


class Publisher:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        bot: Bot,
        *,
        now=time.time,
        sleep=time.sleep,
    ):
        self.settings = settings
        self.store = store
        self.bot = bot
        self.now = now
        self.sleep = sleep

    def pause(self):
        self.store.write("paused", "resume required")

    def _checksum(self, values):
        return _digest(json.dumps([self.settings.tg_owner_user_id, *values]).encode())

    def _history(self):
        values = [self.store.read(name) for name in HISTORY]
        if not all(values) or self.store.read("history-checksum") != self._checksum(
            values
        ):
            return None
        return values

    def reason(self, sample: Sample | None = None, *, force=False) -> str | None:
        connection = self.store.read("business-connection")
        if not connection:
            return "connect Telegram"
        if (
            self.settings.tg_business_connection_id
            and connection != self.settings.tg_business_connection_id
        ):
            return CHANGED
        if wait_remaining(self.store, self.now()):
            return "Telegram rate limit active"
        if self.store.read("publishing") is not None:
            return "unfinished publication; inspect profile and resume"
        if self.store.read("paused") is not None:
            return "paused; resume required"
        history = self._history()
        if not history:
            return "missing or damaged publication history; resume required"
        if connection != history[-1]:
            return CHANGED
        if sample is None or force:
            return None
        _, _, hp, cycle, published, _ = history
        if self.settings.force_update_on_new_cycle and sample.cycle != int(cycle):
            return None
        if self.now() - float(published) < self.settings.publish_interval_minutes * 60:
            return "publication interval"
        if abs(sample.hp - int(hp)) < self.settings.hp_change_threshold:
            return "HP threshold"
        return None

    def _connection(self):
        connection = self.store.read("business-connection")
        configured = self.settings.tg_business_connection_id
        if not connection or (configured and connection != configured):
            raise PublishError("Run connect first")
        if wait_remaining(self.store, self.now()):
            raise PublishError("Telegram rate limit active")
        return connection

    def resume(self, sample):
        """After explicit consent, finish any interrupted pass before sampling."""
        self.pause()
        connection = self._connection()
        if self.store.read("publishing") is not None:
            return self._recover(connection)
        return self._publish(connection, sample(), True)

    def publish(self, sample: Sample, *, force=False, resume=False) -> str:
        if resume:
            return self.resume(lambda: sample)
        reason = self.reason(sample, force=force)
        if reason:
            if reason == CHANGED:
                self.pause()
            return reason
        connection = self._connection()
        try:
            return self._publish(connection, sample, resume)
        except (TelegramError, PublishError, avatar.AvatarError) as error:
            if (
                isinstance(error, (Denied, PublishError))
                or self.store.read("publishing") is not None
            ):
                self.pause()
            raise

    def _publish(self, connection, sample, resume):
        history = self._history()
        self.bot.verify(connection)
        visible = self.bot.photo()
        before = _key(visible)
        owned = bool(history and before == history[:2])
        if not owned and not resume:
            raise PublishError("Current photo changed or hidden; inspect before resume")

        data = avatar.render(self.settings, sample.hp)
        journal = {
            "sha256": _digest(data),
            "connection": connection,
            "target": before,
            "hp": sample.hp,
            "cycle": sample.cycle,
        }
        self.store.write_bytes("pending.jpg", data)
        self._pending(journal)
        if owned:
            self._check(connection, before)
            self._mark(journal, "removing")
            self.bot.remove(connection)
            self._mark(journal, "removed")
            baseline = _key(self.bot.photo())
            if baseline == before:
                raise PublishError("Removal not yet visible")
        else:
            baseline = before
        journal["baseline"] = baseline
        if owned:
            self._mark(journal, "removed")
        return self._finish(connection, journal, data)

    def _finish(self, connection, journal, data):
        self._upload(connection, journal)
        photo = self._confirm(journal, data)
        return self._commit(photo, journal, connection)

    def _recover(self, connection):
        journal = self.store.read_json("publishing")
        signature = journal.pop("checksum", None) if isinstance(journal, dict) else None
        if not signature or signature != self._checksum([journal]):
            raise PublishError("Damaged publication journal")
        if journal.get("connection") != connection:
            raise PublishError("Publication belongs to another Telegram connection")
        data = self._pending(journal)
        self.bot.verify(connection)
        visible = self.bot.photo()
        current = _key(visible)
        phase = journal["phase"]
        if phase == "removing":
            # An uncertain removal is never repeated. Resume can only add.
            journal["baseline"] = journal["target"]
        elif phase == "removed":
            # If interrupted before the first post-removal read, only a blank
            # profile can be distinguished from an unexpected new picture.
            journal.setdefault("baseline", None)
        elif phase == "uploading":
            if (
                visible
                and _new_id(visible, journal)
                and avatar.matches(data, visible.data)
            ):
                return self._commit(current, journal, connection)
        elif phase != "deferred":
            raise PublishError("Unknown publication phase")
        if current != journal["baseline"]:
            raise PublishError(
                "Profile changed since interruption, inspect before recovery"
            )
        return self._finish(connection, journal, data)

    def _commit(self, photo, journal, connection):
        values = [
            *photo,
            str(journal["hp"]),
            str(journal["cycle"]),
            str(self.now()),
            connection,
        ]
        for name, value in zip(HISTORY, values):
            self.store.write(name, value)
        self.store.write("history-checksum", self._checksum(values))
        self.store.remove("paused")
        self.store.remove("publishing")
        self.store.remove("pending.jpg")
        return "published"

    def _mark(self, journal, phase):
        entry = dict(journal, phase=phase)
        entry["checksum"] = self._checksum([entry])
        self.store.write_json("publishing", entry)

    def _pending(self, journal):
        data = self.store.read_bytes("pending.jpg")
        if not data or _digest(data) != journal["sha256"]:
            raise PublishError("Prepared JPEG changed")
        avatar.decode(data)
        return data

    def _check(self, connection, expected):
        self.bot.verify(connection)
        if _key(self.bot.photo()) != expected:
            raise PublishError("Profile changed during publication")

    def _upload(self, connection, journal):
        for attempt in range(self.settings.retry_count + 1):
            self._check(connection, journal["baseline"])
            data = self._pending(journal)
            self._mark(journal, "uploading")
            try:
                self.bot.upload(connection, data)
                return
            except SafeRetry:
                delay = max(
                    self.settings.retry_delay_seconds * 2**attempt,
                    wait_remaining(self.store, self.now()),
                )
                self.store.write_json("flood-wait", self.now() + delay)
                self._mark(journal, "deferred")
                if (
                    attempt == self.settings.retry_count
                    or delay > self.settings.tg_timeout_seconds
                ):
                    raise PublishError(
                        "Upload deferred; inspect profile and resume"
                    ) from None
                self.sleep(delay)
            except Denied:
                raise
            except TelegramError:
                return  # Ambiguous POST. Only reconciliation reads are safe.

    def _confirm(self, journal, data):
        for attempt in range(self.settings.retry_count + 1):
            if wait_remaining(self.store, self.now()):
                break
            photo = self.bot.photo()
            if photo and _new_id(photo, journal):
                if avatar.matches(data, photo.data):
                    return _key(photo)
                break
            if attempt < self.settings.retry_count:
                self.sleep(self.settings.retry_delay_seconds * 2**attempt)
        raise PublishError("Upload unconfirmed; inspect profile and resume")

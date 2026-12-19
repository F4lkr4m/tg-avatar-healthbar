"""Minimal Telegram Business API. Treat all request URLs as secrets."""

import json
import math
import re
import time
from dataclasses import dataclass

import httpx

from health.config import Settings
from health.http import retry_after
from health.store import Store


class TelegramError(RuntimeError):
    pass


class Denied(TelegramError):
    pass


class SafeRetry(TelegramError):
    """Connect failed before sending or Telegram explicitly refused with 429."""


@dataclass(frozen=True, repr=False)
class Photo:
    id: str
    data: bytes


def wait_remaining(store, now):
    value = store.read_json("flood-wait")
    if value is None:
        return 0
    if type(value) not in (int, float) or not 0 < value < math.inf:
        raise TelegramError("Invalid Telegram wait deadline")
    return max(0, value - now)


def _identifier(value):
    return (
        isinstance(value, str)
        and bool(value)
        and value.isprintable()
        and not value.isspace()
    )


class Bot:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        client: httpx.Client,
        *,
        now=time.time,
        sleep=time.sleep,
    ):
        self.settings = settings
        self.store = store
        self.client = client
        self.now = now
        self.sleep = sleep

    def _request(self, endpoint, *, write=False, download=False, **kwargs):
        prefix = "file/" if download else ""
        url = f"https://api.telegram.org/{prefix}bot{self.settings.tg_bot_token}/{endpoint}"
        timeout = self.settings.tg_timeout_seconds
        retries = 0 if write else self.settings.retry_count
        for attempt in range(retries + 1):
            if wait_remaining(self.store, self.now()):
                raise TelegramError("Telegram rate limit active")
            delay = self.settings.retry_delay_seconds * 2**attempt
            try:
                response = self.client.request(
                    "POST" if write else "GET",
                    url,
                    timeout=timeout,
                    follow_redirects=False,
                    **kwargs,
                )
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
                if attempt == retries:
                    raise SafeRetry("Telegram connection failed") from None
            except httpx.RequestError:
                if attempt == retries:
                    raise TelegramError("Telegram request outcome unknown") from None
            else:
                if download and response.status_code == 200:
                    return response.content
                try:
                    body = response.json()
                except (ValueError, RecursionError):
                    body = None
                if not isinstance(body, dict):
                    body = {}
                status = response.status_code
                if status == 200 and body.get("ok") is True and "result" in body:
                    if write and body["result"] is not True:
                        raise TelegramError("Unconfirmed Telegram change")
                    return body["result"]
                if status in (401, 403) or (
                    status == 400 and (write or endpoint == "getBusinessConnection")
                ):
                    raise Denied("Check Telegram binding and permissions")
                if status != 429 and not 500 <= status <= 599:
                    raise TelegramError("Invalid Telegram response")
                server = retry_after(response, self.now())
                params = body.get("parameters")
                seconds = (
                    params.get("retry_after") if isinstance(params, dict) else None
                )
                if type(seconds) is int and seconds > 0:
                    server = max(server, seconds)
                if status == 429 or server:
                    delay = max(delay, server)
                    self.store.write_json("flood-wait", self.now() + delay)
                if attempt == retries or delay > timeout:
                    if (
                        status == 429
                        and body.get("ok") is False
                        and body.get("error_code") == 429
                    ):
                        raise SafeRetry("Telegram rate limited")
                    raise TelegramError("Telegram unavailable")
            self.sleep(delay)

    def verify(self, connection):
        data = self._request(
            "getBusinessConnection", params={"business_connection_id": connection}
        )
        if not (
            isinstance(data, dict)
            and data.get("id") == connection
            and isinstance(data.get("user"), dict)
            and type(data["user"].get("id")) is int
            and data["user"]["id"] == self.settings.tg_owner_user_id
            and data.get("is_enabled") is True
            and isinstance(data.get("rights"), dict)
            and data["rights"].get("can_edit_profile_photo") is True
        ):
            raise Denied("Check Telegram owner and photo permissions")

    def _discover_connection(self):
        # Advancing the offset acknowledges old events on this dedicated bot.
        # Long-poll only once, then drain full pages without waiting for events.
        params = {
            "allowed_updates": json.dumps(["business_connection"]),
            "timeout": max(0, int(self.settings.tg_timeout_seconds) - 2),
            "limit": 100,
        }
        connection = None
        deadline = self.now() + self.settings.tg_timeout_seconds
        for _ in range(10):
            updates = self._request("getUpdates", params=params)
            if not isinstance(updates, list):
                raise TelegramError("Invalid Telegram updates")
            for update in updates:
                item = (
                    update.get("business_connection")
                    if isinstance(update, dict)
                    else None
                )
                if (
                    isinstance(item, dict)
                    and isinstance(item.get("user"), dict)
                    and item["user"].get("id") == self.settings.tg_owner_user_id
                ):
                    connection = item.get("id")
            if len(updates) < params["limit"]:
                return connection
            last = updates[-1]
            cursor = last.get("update_id") if isinstance(last, dict) else None
            if type(cursor) is not int or cursor < params.get("offset", 0):
                raise TelegramError("Invalid Telegram update offset")
            if self.now() >= deadline:
                break
            params.update(offset=cursor + 1, timeout=0)
        raise TelegramError("Telegram update backlog; retry connect or configure ID")

    def connect(self):
        connection = (
            self.settings.tg_business_connection_id or self._discover_connection()
        )
        if not _identifier(connection):
            raise TelegramError(
                "No owner connection found; retry connect or configure ID"
            )
        self.verify(connection)
        self.store.write("paused", "connected")
        self.store.write("business-connection", connection)

    def photo(self) -> Photo | None:
        # The gallery can still list an old photo first after a successful
        # replacement. Only the current private chat photo identifies the target.
        owner = self.settings.tg_owner_user_id
        result = self._request("getChat", params={"chat_id": owner})
        try:
            if (
                not isinstance(result, dict)
                or result.get("type") != "private"
                or type(result.get("id")) is not int
                or result["id"] != owner
            ):
                raise ValueError
            if "photo" not in result:
                return None
            photo = result["photo"]
            file_id = photo["big_file_id"]
            unique_id = photo["big_file_unique_id"]
            if not _identifier(file_id) or not _identifier(unique_id):
                raise ValueError
            path = self._request("getFile", params={"file_id": file_id})["file_path"]
            if not re.fullmatch(r"[A-Za-z0-9_./-]+", path) or ".." in path:
                raise ValueError
            return Photo(unique_id, self._request(path, download=True))
        except (KeyError, ValueError, TypeError):
            raise TelegramError("Cannot read current Telegram photo") from None

    def remove(self, connection):
        self._request(
            "removeBusinessAccountProfilePhoto",
            write=True,
            json={"business_connection_id": connection, "is_public": False},
        )

    def upload(self, connection, data):
        self._request(
            "setBusinessAccountProfilePhoto",
            write=True,
            data={
                "business_connection_id": connection,
                "is_public": "false",
                "photo": json.dumps({"type": "static", "photo": "attach://avatar"}),
            },
            files={"avatar": ("avatar.jpg", data, "image/jpeg")},
        )

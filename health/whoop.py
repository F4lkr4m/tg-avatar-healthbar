"""WHOOP OAuth and cycle-scoped health data."""

import math
import secrets
import string
import time
from collections import Counter
from dataclasses import dataclass
from urllib.parse import parse_qs, parse_qsl, urlencode

import httpx

from health.config import DEFAULT_HP, ConfigError, HpSettings, Settings, redirect_parts
from health.http import RequestFailed, request
from health.store import Store, StoreError

ORIGIN = "https://api.prod.whoop.com"
AUTH_URL = f"{ORIGIN}/oauth/oauth2/auth"
TOKEN_URL = f"{ORIGIN}/oauth/oauth2/token"
CYCLE_URL = f"{ORIGIN}/developer/v2/cycle"
SCOPES = "read:recovery read:cycles offline"
REFRESH_MARGIN_SECONDS = 30
RETRY_AT_FILE = "whoop-retry-at"


class WhoopError(RuntimeError):
    pass


class AuthorizationRequired(WhoopError):
    pass


class DataUnavailable(WhoopError):
    pass


@dataclass(frozen=True, repr=False)
class Sample:
    cycle: int
    recovery: float
    strain: float | None
    hp: int


@dataclass(frozen=True, repr=False)
class Tokens:
    access_token: str
    refresh_token: str
    expires_at: float

    @classmethod
    def from_state(cls, data):
        if isinstance(data, dict):
            access = data.get("access_token")
            refresh = data.get("refresh_token")
            expires = data.get("expires_at")
            if (
                _is_token(access)
                and _is_token(refresh)
                and _number(expires)
                and expires > 0
            ):
                return cls(access, refresh, expires)
        raise AuthorizationRequired("WHOOP authorization required")


def _number(value) -> bool:
    return type(value) in (float, int) and -math.inf < value < math.inf


def _is_token(value) -> bool:
    return (
        isinstance(value, str)
        and value.isascii()
        and all(33 <= ord(char) <= 126 for char in value)
        and bool(value)
    )


def hp(recovery: float, strain: float | None, settings: HpSettings = DEFAULT_HP) -> int:
    value = recovery
    if settings.hp_mode == "dynamic":
        if strain is None:
            raise DataUnavailable("WHOOP strain is unavailable")
        share = min(1.0, max(0.0, strain / settings.hp_strain_max))
        value *= 1 - settings.hp_strain_weight * share**settings.hp_strain_exponent
    return max(settings.hp_min, min(settings.hp_max, round(value)))


class Whoop:
    """Commands must hold the same Store lock when exchanging or refreshing credentials."""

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
        self._state: str | None = None

    def authorization_url(self) -> str:
        alphabet = string.ascii_letters + string.digits
        self._state = "".join(secrets.choice(alphabet) for _ in range(8))
        params = {
            "response_type": "code",
            "client_id": self.settings.whoop_client_id,
            "redirect_uri": self.settings.whoop_redirect_uri,
            "scope": SCOPES,
            "state": self._state,
        }
        return f"{AUTH_URL}?{urlencode(params)}"

    def authorize(self, callback_url: str) -> None:
        if self._state is None:
            raise WhoopError("Start a WHOOP authorization request first")
        expected = redirect_parts(self.settings.whoop_redirect_uri)
        try:
            actual = redirect_parts(callback_url)
        except ConfigError:
            raise WhoopError("Invalid WHOOP authorization redirect") from None
        if (actual.scheme, actual.netloc, actual.path) != (
            expected.scheme,
            expected.netloc,
            expected.path,
        ):
            raise WhoopError("WHOOP authorization redirect does not match")
        actual_query = parse_qsl(actual.query, keep_blank_values=True)
        registered = Counter(parse_qsl(expected.query, keep_blank_values=True))
        actual_registered = Counter(
            pair
            for pair in actual_query
            if pair[0]
            not in {
                "code",
                "state",
                "scope",
                "error",
                "error_description",
                "error_uri",
            }
        )
        if registered != actual_registered:
            raise WhoopError("WHOOP authorization redirect does not match")
        query = parse_qs(actual.query, keep_blank_values=True)
        if "scope" in query:
            scopes = query["scope"]
            if len(scopes) != 1 or sorted(scopes[0].split()) != sorted(SCOPES.split()):
                raise WhoopError("WHOOP authorization scopes do not match")
        states = query.get("state", [])
        if len(states) != 1 or not secrets.compare_digest(
            states[0].encode(), self._state.encode()
        ):
            raise WhoopError("WHOOP authorization state does not match")
        codes = query.get("code", [])
        if "error" in query or len(codes) != 1 or not codes[0]:
            raise WhoopError("WHOOP authorization returned no usable code")
        self._state = None
        self._exchange(
            {
                "grant_type": "authorization_code",
                "code": codes[0],
                "redirect_uri": self.settings.whoop_redirect_uri,
            }
        )

    def _exchange(self, form: dict[str, str]) -> Tokens:
        response = self._request(
            "POST",
            TOKEN_URL,
            data={
                **form,
                "client_id": self.settings.whoop_client_id,
                "client_secret": self.settings.whoop_client_secret,
            },
        )
        if response.status_code in (401, 403):
            raise AuthorizationRequired("WHOOP authorization required")
        if (
            response.status_code == 400
            and self._json(response).get("error") == "invalid_grant"
        ):
            raise AuthorizationRequired("WHOOP authorization required")
        if response.status_code != 200:
            raise WhoopError(
                f"WHOOP token exchange failed (HTTP {response.status_code})"
            )
        data = self._json(response)
        access = data.get("access_token")
        refresh = data.get("refresh_token")
        expires_in = data.get("expires_in")
        if (
            not _is_token(access)
            or not _is_token(refresh)
            or not _number(expires_in)
            or expires_in <= 0
        ):
            raise WhoopError("WHOOP token response is incomplete")
        expires_at = self.now() + expires_in
        if not _number(expires_at):
            raise WhoopError("WHOOP token expiration is invalid")
        tokens = Tokens(access, refresh, expires_at)
        self.store.write_json(
            "whoop-tokens",
            {
                "access_token": tokens.access_token,
                "refresh_token": tokens.refresh_token,
                "expires_at": tokens.expires_at,
            },
        )
        return tokens

    def _refresh(self, tokens: Tokens) -> Tokens:
        return self._exchange(
            {
                "grant_type": "refresh_token",
                "refresh_token": tokens.refresh_token,
                "scope": "offline",
            }
        )

    def sample(self) -> Sample:
        try:
            saved = self.store.read_json("whoop-tokens")
        except StoreError:
            raise AuthorizationRequired(
                "Stored WHOOP credentials are unreadable"
            ) from None
        tokens = Tokens.from_state(saved)
        if tokens.expires_at <= self.now() + REFRESH_MARGIN_SECONDS:
            tokens = self._refresh(tokens)
        refreshed = False

        def get(url, **kwargs):
            nonlocal refreshed, tokens
            while True:
                response = self._request(
                    "GET",
                    url,
                    headers={"Authorization": f"Bearer {tokens.access_token}"},
                    **kwargs,
                )
                if response.status_code != 401:
                    break
                if refreshed:
                    raise AuthorizationRequired("WHOOP authorization required")
                tokens = self._refresh(tokens)
                refreshed = True
            if response.status_code == 403:
                raise AuthorizationRequired("WHOOP authorization required")
            if response.status_code == 404:
                raise DataUnavailable("WHOOP data is unavailable for the current cycle")
            if response.status_code != 200:
                raise WhoopError(
                    f"WHOOP data request failed (HTTP {response.status_code})"
                )
            return self._json(response)

        cycle = self._latest_cycle(get)
        cycle_id = cycle["id"]
        strain = self._score(cycle, "strain")
        if self.settings.hp_mode == "dynamic" and strain is None:
            raise DataUnavailable("WHOOP strain is unavailable for the current cycle")
        recovery_data = get(f"{CYCLE_URL}/{cycle_id}/recovery")
        if (
            type(recovery_data.get("cycle_id")) is not int
            or recovery_data["cycle_id"] != cycle_id
        ):
            raise DataUnavailable("WHOOP recovery does not match the current cycle")
        recovery = self._score(recovery_data, "recovery_score")
        if recovery is None or recovery_data["score"].get("user_calibrating"):
            raise DataUnavailable("WHOOP recovery is unavailable for the current cycle")
        if self._latest_cycle(get)["id"] != cycle_id:
            raise DataUnavailable("WHOOP cycle changed while reading data")
        return Sample(cycle_id, recovery, strain, hp(recovery, strain, self.settings))

    @staticmethod
    def _latest_cycle(get):
        data = get(CYCLE_URL, params={"limit": 1})
        records = data.get("records")
        if (
            not isinstance(records, list)
            or not records
            or not isinstance(records[0], dict)
        ):
            raise DataUnavailable("WHOOP cycle is unavailable")
        cycle = records[0]
        cycle_id = cycle.get("id")
        if type(cycle_id) is not int or cycle_id == 0 or cycle.get("end") is not None:
            raise DataUnavailable("WHOOP cycle is unavailable")
        return cycle

    @staticmethod
    def _score(record, name) -> float | None:
        score = record.get("score")
        if record.get("score_state") != "SCORED" or not isinstance(score, dict):
            return None
        value = score.get(name)
        if (
            not _number(value)
            or value < 0
            or (name == "recovery_score" and value > 100)
        ):
            return None
        return float(value)

    def _request(self, method, url, **kwargs):
        earliest = self.store.read_json(RETRY_AT_FILE)
        if earliest is not None:
            if not _number(earliest) or earliest <= 0:
                raise StoreError("Invalid WHOOP retry deadline")
            if self.now() < earliest:
                raise WhoopError("WHOOP requested a delay before further requests")
            self.store.remove(RETRY_AT_FILE)
        try:
            return request(
                self.client,
                method,
                url,
                timeout=self.settings.http_timeout_seconds,
                retry_count=self.settings.retry_count,
                retry_delay=self.settings.retry_delay_seconds,
                sleep=self.sleep,
                now=self.now,
                save_retry_at=lambda deadline: self.store.write_json(
                    RETRY_AT_FILE, deadline
                ),
                **kwargs,
            )
        except RequestFailed:
            raise WhoopError("Could not reach WHOOP") from None

    @staticmethod
    def _json(response: httpx.Response) -> dict:
        try:
            data = response.json()
        except (ValueError, RecursionError):
            raise WhoopError("WHOOP returned invalid JSON") from None
        if not isinstance(data, dict):
            raise WhoopError("WHOOP returned invalid data")
        return data

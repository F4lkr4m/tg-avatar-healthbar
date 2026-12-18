"""Load application settings without executing or interpolating the dotenv file."""

import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import dotenv_values

from scripts.render import DEFAULTS, PALETTES, SHAPE_PLACEMENTS, SHAPES, resolve_place


class ConfigError(ValueError):
    pass


def redirect_parts(uri: str):
    try:
        parts = urlsplit(uri)
        if (
            parts.scheme not in ("https", "http")
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or "#" in uri
            or "\\" in uri
            or any(char.isspace() or ord(char) < 32 for char in uri)
            or (
                parts.scheme == "http"
                and parts.hostname not in ("localhost", "127.0.0.1", "::1")
            )
        ):
            raise ValueError
        _ = parts.port
        return parts
    except ValueError:
        raise ConfigError("Invalid WHOOP redirect URI") from None


@dataclass(frozen=True, kw_only=True)
class HpSettings:
    hp_mode: str = "dynamic"
    hp_min: int = 0
    hp_max: int = 100
    hp_strain_weight: float = 1.0
    hp_strain_max: float = 21.0
    hp_strain_exponent: float = 2.0


DEFAULT_HP = HpSettings()


@dataclass(frozen=True, kw_only=True)
class Settings(HpSettings):
    whoop_client_id: str = field(repr=False)
    whoop_client_secret: str = field(repr=False)
    whoop_redirect_uri: str = field(repr=False)
    tg_bot_token: str = field(repr=False)
    tg_owner_user_id: int
    tg_business_connection_id: str | None = field(default=None, repr=False)
    avatar_path: Path
    output_path: Path
    data_dir: Path
    shape: str
    palette: str
    place: str
    show_digit: bool
    poll_interval_minutes: float
    publish_interval_minutes: float
    hp_change_threshold: int
    force_update_on_new_cycle: bool
    timezone: ZoneInfo
    http_timeout_seconds: float
    retry_count: int
    retry_delay_seconds: float
    tg_timeout_seconds: float
    log_level: str

    @classmethod
    def load(
        cls,
        env_file: str | Path = ".env",
        environ: Mapping[str, str] | None = None,
    ) -> "Settings":
        values = {}
        try:
            with Path(env_file).open(encoding="utf-8") as stream:
                values.update(dotenv_values(stream=stream, interpolate=False))
        except FileNotFoundError:
            pass
        except (OSError, UnicodeError):
            raise ConfigError("Could not read environment file") from None
        values.update(os.environ if environ is None else environ)

        def required(key):
            value = values.get(key)
            if not value:
                raise ConfigError(f"{key} is required")
            return value

        def secret(key):
            file_key = f"{key}_FILE"
            if key in values and file_key in values:
                raise ConfigError(f"Specify only one of {key} and {file_key}")
            if file_key not in values:
                return required(key)
            try:
                value = (
                    Path(required(file_key)).read_text(encoding="utf-8").rstrip("\r\n")
                )
            except (OSError, UnicodeError, ValueError):
                raise ConfigError(f"Could not read {file_key}") from None
            if not value:
                raise ConfigError(f"{file_key} is empty")
            return value

        def number(
            key, default, cast=float, minimum=0, maximum=math.inf, *, positive=False
        ):
            raw = values.get(key, default)
            try:
                value = cast(raw)
                if (
                    (cast is float and not math.isfinite(value))
                    or not minimum <= value <= maximum
                    or (positive and value <= 0)
                ):
                    raise ValueError
            except (ValueError, TypeError):
                raise ConfigError(f"Invalid {key}") from None
            return value

        def bool_value(key, default):
            raw = values.get(key, default)
            if raw in ("true", "1", "yes", "on"):
                return True
            if raw in ("false", "0", "no", "off"):
                return False
            raise ConfigError(f"Invalid {key}")

        def choice(key, default, options):
            value = values.get(key, default)
            if value not in options:
                raise ConfigError(f"Invalid {key}")
            return value

        def path(key, default=None):
            value = values.get(key, default)
            if not value or "\0" in value:
                raise ConfigError(f"Invalid {key}")
            return Path(value)

        redirect = required("WHOOP_REDIRECT_URI")
        redirect_query = parse_qsl(
            redirect_parts(redirect).query, keep_blank_values=True
        )
        if any(
            key in ("state", "code", "scope", "error", "error_description", "error_uri")
            for key, _ in redirect_query
        ):
            raise ConfigError("Invalid WHOOP redirect URI")

        shape = choice("SHAPE", DEFAULTS["shape"], SHAPES)
        place = resolve_place(shape, values.get("PLACE"))
        if place not in SHAPE_PLACEMENTS[shape]:
            raise ConfigError("Invalid PLACE for SHAPE")

        try:
            timezone = ZoneInfo(values.get("TIMEZONE", "Europe/Moscow"))
        except (TypeError, ValueError, ZoneInfoNotFoundError):
            raise ConfigError("Invalid TIMEZONE") from None

        token = secret("TG_BOT_TOKEN")
        if re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token) is None:
            raise ConfigError("Invalid TG_BOT_TOKEN")

        defaults = DEFAULT_HP
        hp_min = number("HP_MIN", defaults.hp_min, int, maximum=100)
        hp_max = number("HP_MAX", defaults.hp_max, int, maximum=100)
        if hp_min > hp_max:
            raise ConfigError("HP_MIN must not exceed HP_MAX")

        return cls(
            whoop_client_id=secret("WHOOP_CLIENT_ID"),
            whoop_client_secret=secret("WHOOP_CLIENT_SECRET"),
            whoop_redirect_uri=redirect,
            tg_bot_token=token,
            tg_owner_user_id=number("TG_OWNER_USER_ID", None, int, positive=True),
            tg_business_connection_id=values.get("TG_BUSINESS_CONNECTION_ID") or None,
            avatar_path=path("AVATAR_PATH"),
            output_path=path("OUTPUT_PATH", "out/preview.jpg"),
            data_dir=path("DATA_DIR", "data"),
            shape=shape,
            palette=choice("PALETTE", DEFAULTS["palette"], PALETTES),
            place=place,
            show_digit=bool_value("SHOW_DIGIT", "true"),
            poll_interval_minutes=number("POLL_INTERVAL_MINUTES", 15, positive=True),
            publish_interval_minutes=number("PUBLISH_INTERVAL_MINUTES", 60),
            hp_change_threshold=number("HP_CHANGE_THRESHOLD", 5, int, maximum=100),
            force_update_on_new_cycle=bool_value("FORCE_UPDATE_ON_NEW_CYCLE", "true"),
            timezone=timezone,
            hp_mode=choice("HP_MODE", defaults.hp_mode, ("dynamic", "recovery")),
            hp_min=hp_min,
            hp_max=hp_max,
            hp_strain_weight=number(
                "HP_STRAIN_WEIGHT", defaults.hp_strain_weight, maximum=1
            ),
            hp_strain_max=number(
                "HP_STRAIN_MAX", defaults.hp_strain_max, positive=True
            ),
            hp_strain_exponent=number(
                "HP_STRAIN_EXPONENT", defaults.hp_strain_exponent, positive=True
            ),
            http_timeout_seconds=number("HTTP_TIMEOUT_SECONDS", 15, positive=True),
            retry_count=number("RETRY_COUNT", 3, int),
            retry_delay_seconds=number("RETRY_DELAY_SECONDS", 5),
            tg_timeout_seconds=number("TG_TIMEOUT_SECONDS", 20, positive=True),
            log_level=choice(
                "LOG_LEVEL", "INFO", ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
            ),
        )

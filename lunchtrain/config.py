"""Settings from the environment (the old .env keeps working)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from zoneinfo import ZoneInfo

DEFAULT_PLACES = ("302동식당", "301동식당", "301동 교직원식당", "두레미담")


class ConfigError(RuntimeError):
    pass


def _csv(value: str | None) -> list[str]:
    return [part.strip() for part in (value or "").split(",") if part.strip()]


def _int(env: Mapping[str, str], keys: tuple[str, ...], default: int) -> int:
    for key in keys:
        raw = env.get(key, "").strip()
        if raw:
            try:
                return int(raw)
            except ValueError as exc:
                raise ConfigError(f"{key} must be a whole number, got {raw!r}") from exc
    return default


@dataclass(frozen=True)
class Config:
    app_id: str
    app_secret: str
    domain: str = "https://open.larksuite.com"
    db_path: str = "lunchtrain.sqlite3"
    timezone: str = "Asia/Seoul"
    # Minutes before departure when the passengers are reminded.
    remind_minutes: int = 5
    # Trains that may be open at once in one chat.
    max_active: int = 3
    # Where trains asked for in a DM are posted (also settable with "/lunchtrain 여기" in a group).
    default_chat_id: str = ""
    # Who may use "/lunchtrain 여기". Empty: anybody.
    admin_open_ids: frozenset[str] = frozenset()
    places: tuple[str, ...] = DEFAULT_PLACES
    heartbeat_path: str = "/tmp/lunchtrain.heartbeat"
    log_level: str = "INFO"
    # The internal API (lunchtrain/api.py) the dashboard asks to post a train. Off without a token.
    api_token: str = ""
    api_port: int = 8080
    # Chats the API may post to (the first is the default); empty: only the default group.
    api_chats: tuple[str, ...] = ()

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Config":
        env = os.environ if env is None else env
        app_id = env.get("APP_ID", "").strip()
        app_secret = env.get("APP_SECRET", "").strip()
        if not app_id or not app_secret:
            raise ConfigError("APP_ID and APP_SECRET are required")
        # LARK_HOST, REMINDER_TIME_BEFORE_MINUTES and OPEN_IDS are the names the first version used.
        domain = (env.get("LARK_DOMAIN") or env.get("LARK_HOST") or cls.domain).strip().rstrip("/")
        places = tuple(_csv(env.get("LUNCH_PLACES"))) or DEFAULT_PLACES
        admins = frozenset(_csv(env.get("ADMIN_OPEN_IDS")) or _csv(env.get("OPEN_IDS")))
        timezone = env.get("TZ", "").strip() or cls.timezone
        try:
            ZoneInfo(timezone)
        except Exception as exc:  # noqa: BLE001 - unknown zone name
            raise ConfigError(f"unknown time zone {timezone!r}") from exc
        return cls(
            app_id=app_id,
            app_secret=app_secret,
            domain=domain,
            db_path=env.get("DB_PATH", "").strip() or cls.db_path,
            timezone=timezone,
            remind_minutes=_int(env, ("LUNCH_REMIND_MINUTES", "REMINDER_TIME_BEFORE_MINUTES"), cls.remind_minutes),
            max_active=_int(env, ("LUNCH_MAX_ACTIVE",), cls.max_active),
            default_chat_id=env.get("LUNCH_CHAT_ID", "").strip(),
            admin_open_ids=admins,
            places=places,
            log_level=(env.get("LOG_LEVEL", "").strip() or cls.log_level).upper(),
            api_token=env.get("LUNCH_API_TOKEN", "").strip(),
            api_port=_int(env, ("LUNCH_API_PORT",), cls.api_port),
            api_chats=tuple(_csv(env.get("LUNCH_API_CHATS"))),
        )

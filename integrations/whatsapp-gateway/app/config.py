"""Runtime configuration, read from environment variables only.

No phone number, token or key is ever hardcoded here: every secret and every
personal identifier comes from the environment (Render env vars in production,
a local .env file in development).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

ADMIN_MODES = ("admin", "ignore")


def normalize_chat_id(raw: str) -> str | None:
    """Normalize a phone number or chatId to Green-API's ``<digits>@c.us`` form.

    Accepts ``9665XXXXXXXX``, ``+966 5X XXX XXXX``, ``009665...`` and
    ``9665XXXXXXXX@c.us``. Returns ``None`` for empty or non-personal ids
    (groups ``@g.us`` and anything without digits).
    """
    value = raw.strip()
    if not value:
        return None
    if "@" in value:
        local, _, domain = value.partition("@")
        if domain.lower() != "c.us":
            return None
        value = local
    digits = re.sub(r"\D", "", value)
    if digits.startswith("00"):
        digits = digits[2:]
    return f"{digits}@c.us" if digits else None


def parse_admin_numbers(raw: str | None) -> frozenset[str]:
    """Parse the comma-separated ADMIN_NUMBERS env var into normalized chatIds."""
    if not raw:
        return frozenset()
    ids = (normalize_chat_id(part) for part in raw.split(","))
    return frozenset(i for i in ids if i)


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    green_api_id_instance: str = ""
    green_api_token: str = ""
    green_api_base_url: str = "https://api.green-api.com"
    webhook_token: str = ""
    admin_numbers: frozenset[str] = field(default_factory=frozenset)
    admin_mode: str = "admin"
    llm_base_url: str = "http://localhost:3001/v1"
    llm_api_key: str = ""
    llm_model: str = "auto"
    llm_timeout_seconds: int = 60
    max_message_age_seconds: int = 300
    dedup_ttl_seconds: int = 3600

    @classmethod
    def from_env(cls) -> "Settings":
        admin_mode = os.environ.get("ADMIN_MODE", "admin").strip().lower()
        if admin_mode not in ADMIN_MODES:
            raise ValueError(f"ADMIN_MODE must be one of {ADMIN_MODES}, got {admin_mode!r}")
        return cls(
            green_api_id_instance=os.environ.get("GREEN_API_ID_INSTANCE", "").strip(),
            green_api_token=os.environ.get("GREEN_API_TOKEN", "").strip(),
            green_api_base_url=os.environ.get(
                "GREEN_API_BASE_URL", "https://api.green-api.com"
            ).rstrip("/"),
            webhook_token=os.environ.get("WEBHOOK_TOKEN", "").strip(),
            admin_numbers=parse_admin_numbers(os.environ.get("ADMIN_NUMBERS")),
            admin_mode=admin_mode,
            llm_base_url=os.environ.get("LLM_BASE_URL", "http://localhost:3001/v1").rstrip("/"),
            llm_api_key=os.environ.get("LLM_API_KEY", "").strip(),
            llm_model=os.environ.get("LLM_MODEL", "auto").strip() or "auto",
            llm_timeout_seconds=_int_env("LLM_TIMEOUT_SECONDS", 60),
            max_message_age_seconds=_int_env("MAX_MESSAGE_AGE_SECONDS", 300),
            dedup_ttl_seconds=_int_env("DEDUP_TTL_SECONDS", 3600),
        )

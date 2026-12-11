"""Strict filtering of Green-API webhooks.

Every webhook is classified *before* any AI work is scheduled. Only a fresh,
first-time, inbound, one-to-one text message from someone other than the bot
itself may ever reach a model. Everything else is dropped with a reason, which
is what stops reply loops:

* the bot's own replies come back as ``outgoingAPIMessageReceived`` /
  ``outgoingMessageReceived`` (or carry ``fromMe: true``), and would otherwise
  be answered again, forever;
* Green-API re-delivers a webhook when the endpoint is slow, so the same
  ``idMessage`` must only be processed once.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any

from .config import Settings, normalize_chat_id

ALLOWED_WEBHOOK_TYPE = "incomingMessageReceived"


class Route(str, Enum):
    IGNORE = "ignore"
    ADMIN = "admin"  # owner's personal number in Admin Mode
    CUSTOMER = "customer"  # business client -> Nova and the team


@dataclass(frozen=True)
class Decision:
    route: Route
    reason: str
    chat_id: str | None = None
    text: str | None = None
    id_message: str | None = None


def _ignore(reason: str) -> Decision:
    return Decision(Route.IGNORE, reason)


def _is_truthy_from_me(payload: dict[str, Any]) -> bool:
    """True when any known location in the payload flags the message as ours."""
    candidates = [payload.get("fromMe")]
    for key in ("messageData", "senderData"):
        section = payload.get(key)
        if isinstance(section, dict):
            candidates.append(section.get("fromMe"))
    return any(c is True or str(c).lower() == "true" for c in candidates if c is not None)


def extract_text(message_data: dict[str, Any]) -> str | None:
    """Return the text of a text-like Green-API message, or None for media etc."""
    type_message = message_data.get("typeMessage")
    if type_message == "textMessage":
        text = (message_data.get("textMessageData") or {}).get("textMessage")
    elif type_message in ("extendedTextMessage", "quotedMessage"):
        text = (message_data.get("extendedTextMessageData") or {}).get("text")
    else:
        return None
    if not isinstance(text, str):
        return None
    text = text.strip()
    return text or None


class SeenMessages:
    """Thread-safe TTL set of processed idMessage values (in-process).

    Good for a single Render instance. If the service is ever scaled to several
    instances, swap this for a Redis ``SET key NX EX ttl``.
    """

    def __init__(self, ttl_seconds: int, max_entries: int = 50_000) -> None:
        self._ttl = ttl_seconds
        self._max = max_entries
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()

    def check_and_add(self, key: str, now: float | None = None) -> bool:
        """Record ``key``. Returns True if it was already seen (a duplicate)."""
        now = time.time() if now is None else now
        with self._lock:
            expires = self._seen.get(key)
            if expires is not None and expires > now:
                return True
            if len(self._seen) >= self._max:
                self._purge(now)
            self._seen[key] = now + self._ttl
            return False

    def _purge(self, now: float) -> None:
        for k in [k for k, exp in self._seen.items() if exp <= now]:
            del self._seen[k]
        # Still full: drop the oldest half rather than grow without bound.
        if len(self._seen) >= self._max:
            for k in sorted(self._seen, key=self._seen.__getitem__)[: self._max // 2]:
                del self._seen[k]


def classify(
    payload: Any,
    settings: Settings,
    seen: SeenMessages,
    now: float | None = None,
) -> Decision:
    """Decide what to do with one webhook. Pure apart from the ``seen`` cache."""
    if not isinstance(payload, dict):
        return _ignore("invalid_payload")

    # 1. Only inbound messages. Outgoing echoes, status updates, state changes,
    #    calls etc. are all dropped here.
    type_webhook = payload.get("typeWebhook")
    if type_webhook != ALLOWED_WEBHOOK_TYPE:
        return _ignore(f"type:{type_webhook}")

    # 2. Belt and braces: anything flagged as sent by us is never answered.
    if _is_truthy_from_me(payload):
        return _ignore("from_me")

    sender_data = payload.get("senderData") or {}
    chat_id = normalize_chat_id(str(sender_data.get("chatId") or ""))
    sender = normalize_chat_id(str(sender_data.get("sender") or sender_data.get("chatId") or ""))

    # 3. One-to-one chats only (no groups @g.us, no status@broadcast).
    if not chat_id or not sender or chat_id != sender:
        return _ignore("not_private_chat")

    # 4. Never answer the bot's own number, even if a webhook mislabels it.
    own_wid = normalize_chat_id(str((payload.get("instanceData") or {}).get("wid") or ""))
    if own_wid and sender == own_wid:
        return _ignore("own_number")

    # 5. Stale messages (e.g. a backlog replayed after downtime).
    timestamp = payload.get("timestamp")
    current = time.time() if now is None else now
    if settings.max_message_age_seconds > 0 and isinstance(timestamp, (int, float)):
        if current - timestamp > settings.max_message_age_seconds:
            return _ignore("stale")

    # 6. Text only, for now.
    text = extract_text(payload.get("messageData") or {})
    if text is None:
        return _ignore("unsupported_message_type")

    # 7. Exactly-once per idMessage: Green-API retries slow deliveries.
    id_message = payload.get("idMessage")
    if not isinstance(id_message, str) or not id_message:
        return _ignore("missing_id_message")
    if seen.check_and_add(id_message, now=current):
        return _ignore("duplicate")

    # 8. Admin numbers are separated from the customer bot entirely.
    if sender in settings.admin_numbers:
        if settings.admin_mode == "ignore":
            return _ignore("admin_ignored")
        return Decision(Route.ADMIN, "admin", chat_id, text, id_message)

    return Decision(Route.CUSTOMER, "customer", chat_id, text, id_message)


def mask_chat_id(chat_id: str | None) -> str:
    """Mask a chatId for logs: 9665XXXXXXXX@c.us -> 9665****1234."""
    if not chat_id:
        return "-"
    digits = chat_id.split("@", 1)[0]
    if len(digits) <= 6:
        return "****"
    return f"{digits[:4]}****{digits[-4:]}"

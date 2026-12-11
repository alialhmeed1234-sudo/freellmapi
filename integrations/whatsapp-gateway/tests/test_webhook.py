"""Tests for loop prevention, admin separation and the fast 200 response.

Run:  cd integrations/whatsapp-gateway && python -m pytest -q
"""

from __future__ import annotations

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from app import clients
from app.agents import ADMIN_SYSTEM_PROMPT, NOVA_SYSTEM_PROMPT
from app.config import Settings, normalize_chat_id, parse_admin_numbers
from app.main import create_app

ADMIN = "966500000001@c.us"  # fake test number, not a real person
CUSTOMER = "966500000002@c.us"
BOT = "966500000099@c.us"
TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def make_settings(**overrides) -> Settings:
    base = dict(
        webhook_token=TOKEN,
        admin_numbers=frozenset({ADMIN}),
        admin_mode="admin",
        green_api_id_instance="1101",
        green_api_token="gtoken",
    )
    base.update(overrides)
    return Settings(**base)


def incoming(sender: str = CUSTOMER, text: str = "مرحبا", id_message: str | None = None, **extra):
    payload = {
        "typeWebhook": "incomingMessageReceived",
        "instanceData": {"idInstance": 1101, "wid": BOT, "typeInstance": "whatsapp"},
        "timestamp": int(time.time()),
        "idMessage": id_message or f"ID-{time.time_ns()}",
        "senderData": {"chatId": sender, "sender": sender, "senderName": "x"},
        "messageData": {"typeMessage": "textMessage", "textMessageData": {"textMessage": text}},
    }
    payload.update(extra)
    return payload


@pytest.fixture
def calls(monkeypatch):
    """Replace network calls with recorders."""
    recorded = {"llm": [], "sent": []}

    async def fake_llm(settings, system_prompt, user_text):
        recorded["llm"].append((system_prompt, user_text))
        return "رد تجريبي"

    async def fake_send(settings, chat_id, message):
        recorded["sent"].append((chat_id, message))

    monkeypatch.setattr(clients, "chat_completion", fake_llm)
    monkeypatch.setattr(clients, "send_whatsapp_text", fake_send)
    return recorded


def post(client, payload, headers=AUTH):
    return client.post("/webhooks/green-api", json=payload, headers=headers)


# --- loop prevention -------------------------------------------------------


@pytest.mark.parametrize(
    "type_webhook",
    [
        "outgoingMessageReceived",
        "outgoingAPIMessageReceived",
        "outgoingMessageStatus",
        "stateInstanceChanged",
        "incomingCall",
        None,
    ],
)
def test_non_incoming_types_are_ignored(calls, type_webhook):
    client = TestClient(create_app(make_settings()))
    resp = post(client, incoming(typeWebhook=type_webhook))
    assert resp.status_code == 200
    assert resp.json()["status"] == "ignored"
    assert calls["llm"] == [] and calls["sent"] == []


@pytest.mark.parametrize("where", ["top", "messageData", "senderData"])
def test_from_me_is_ignored(calls, where):
    payload = incoming()
    if where == "top":
        payload["fromMe"] = True
    else:
        payload[where]["fromMe"] = True
    resp = post(TestClient(create_app(make_settings())), payload)
    assert resp.json() == {"status": "ignored", "reason": "from_me"}
    assert calls["sent"] == []


def test_own_number_is_ignored(calls):
    resp = post(TestClient(create_app(make_settings())), incoming(sender=BOT))
    assert resp.json()["reason"] == "own_number"


def test_duplicate_delivery_is_processed_once(calls):
    client = TestClient(create_app(make_settings()))
    payload = incoming(id_message="SAME-ID")
    assert post(client, payload).json()["status"] == "accepted"
    assert post(client, payload).json() == {"status": "ignored", "reason": "duplicate"}
    assert len(calls["sent"]) == 1


def test_group_and_media_and_stale_are_ignored(calls):
    client = TestClient(create_app(make_settings()))
    group = incoming()
    group["senderData"] = {"chatId": "1203630@g.us", "sender": CUSTOMER}
    assert post(client, group).json()["reason"] == "not_private_chat"

    media = incoming()
    media["messageData"] = {"typeMessage": "imageMessage"}
    assert post(client, media).json()["reason"] == "unsupported_message_type"

    stale = incoming(timestamp=int(time.time()) - 3600)
    assert post(client, stale).json()["reason"] == "stale"
    assert calls["sent"] == []


def test_invalid_json_returns_200_ignored(calls):
    client = TestClient(create_app(make_settings()))
    resp = client.post("/webhooks/green-api", content=b"{not json", headers=AUTH)
    assert resp.status_code == 200 and resp.json()["reason"] == "invalid_payload"


def test_wrong_token_is_rejected(calls):
    client = TestClient(create_app(make_settings()))
    resp = post(client, incoming(), headers={"Authorization": "Bearer wrong"})
    assert resp.status_code == 401
    assert calls["llm"] == []


# --- admin separation ------------------------------------------------------


def test_customer_goes_to_nova(calls):
    resp = post(TestClient(create_app(make_settings())), incoming(text="أريد عرض سعر"))
    assert resp.json() == {"status": "accepted", "route": "customer"}
    assert calls["llm"] == [(NOVA_SYSTEM_PROMPT, "أريد عرض سعر")]
    assert calls["sent"] == [(CUSTOMER, "رد تجريبي")]


def test_admin_never_reaches_nova(calls):
    resp = post(TestClient(create_app(make_settings())), incoming(sender=ADMIN, text="لخص اليوم"))
    assert resp.json() == {"status": "accepted", "route": "admin"}
    assert calls["llm"] == [(ADMIN_SYSTEM_PROMPT, "لخص اليوم")]
    assert all(prompt != NOVA_SYSTEM_PROMPT for prompt, _ in calls["llm"])


def test_admin_command_needs_no_llm(calls):
    post(TestClient(create_app(make_settings())), incoming(sender=ADMIN, text="/status"))
    assert calls["llm"] == []
    assert calls["sent"][0][0] == ADMIN


def test_admin_ignore_mode(calls):
    client = TestClient(create_app(make_settings(admin_mode="ignore")))
    resp = post(client, incoming(sender=ADMIN))
    assert resp.json() == {"status": "ignored", "reason": "admin_ignored"}
    assert calls["llm"] == [] and calls["sent"] == []


def test_admin_numbers_parsing():
    parsed = parse_admin_numbers(" +966 50 000 0001 , 00966500000003@c.us, group@g.us,, ")
    assert parsed == frozenset({"966500000001@c.us", "966500000003@c.us"})
    assert normalize_chat_id("966500000001") == "966500000001@c.us"


# --- fast response ---------------------------------------------------------


def test_webhook_returns_before_slow_llm(monkeypatch):
    """The 200 must not wait for the model: the handler only schedules the work."""
    scheduled = []

    async def slow_llm(*_):
        await asyncio.sleep(10)
        return "late"

    monkeypatch.setattr(clients, "chat_completion", slow_llm)
    app = create_app(make_settings())

    from app import main as main_module

    async def record(settings, decision):
        scheduled.append(decision)

    monkeypatch.setattr(main_module, "process_message", record)
    started = time.perf_counter()
    resp = post(TestClient(app), incoming())
    assert resp.status_code == 200
    assert time.perf_counter() - started < 2
    assert len(scheduled) == 1


def test_llm_failure_sends_fallback_to_customer(monkeypatch, calls):
    async def boom(*_):
        raise RuntimeError("upstream down")

    monkeypatch.setattr(clients, "chat_completion", boom)
    post(TestClient(create_app(make_settings())), incoming())
    assert calls["sent"] and calls["sent"][0][0] == CUSTOMER

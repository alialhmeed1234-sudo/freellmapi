"""FastAPI entry point for the Green-API WhatsApp webhook.

The webhook handler does only cheap work (auth + classify) and returns
200 OK immediately. Model calls and the WhatsApp reply run afterwards in
FastAPI BackgroundTasks, so a slow model can never make Green-API time out and
re-send the same webhook.

Run locally:  uvicorn app.main:app --port 8000
"""

from __future__ import annotations

import hmac
import json
import logging

from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.responses import JSONResponse

from . import clients
from .agents import ADMIN_SYSTEM_PROMPT, NOVA_SYSTEM_PROMPT, admin_command_reply
from .config import Settings
from .filters import Decision, Route, SeenMessages, classify, mask_chat_id

logger = logging.getLogger("whatsapp_gateway")

FALLBACK_REPLY = "عذراً، حدث خلل مؤقت. سنعود إليك قريباً."


async def process_message(settings: Settings, decision: Decision) -> None:
    """Background job: produce and send one reply. Never raises."""
    assert decision.chat_id and decision.text
    who = mask_chat_id(decision.chat_id)
    try:
        if decision.route is Route.ADMIN:
            reply = admin_command_reply(decision.text)
            if reply is None:
                reply = await clients.chat_completion(settings, ADMIN_SYSTEM_PROMPT, decision.text)
        else:
            reply = await clients.chat_completion(settings, NOVA_SYSTEM_PROMPT, decision.text)
    except Exception:  # noqa: BLE001 - background task must not crash the worker
        logger.exception("llm_failed route=%s chat=%s", decision.route.value, who)
        if decision.route is Route.ADMIN:
            return  # the owner sees failures in the logs, no canned text needed
        reply = FALLBACK_REPLY

    try:
        await clients.send_whatsapp_text(settings, decision.chat_id, reply)
        logger.info("replied route=%s chat=%s id=%s", decision.route.value, who, decision.id_message)
    except Exception:  # noqa: BLE001
        logger.exception("send_failed route=%s chat=%s", decision.route.value, who)


def _authorized(request: Request, settings: Settings) -> bool:
    """Check Green-API's webhookUrlToken (sent as a Bearer header)."""
    if not settings.webhook_token:
        return True  # not configured: allowed, but a warning is logged at startup
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else header.strip()
    return hmac.compare_digest(token.encode(), settings.webhook_token.encode())


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    seen = SeenMessages(ttl_seconds=settings.dedup_ttl_seconds)
    app = FastAPI(title="Nebras WhatsApp gateway", docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.seen = seen

    if not settings.webhook_token:
        logger.warning("WEBHOOK_TOKEN is not set: the webhook accepts unauthenticated calls")
    if not settings.admin_numbers:
        logger.warning("ADMIN_NUMBERS is empty: every sender is treated as a customer")

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/webhooks/green-api")
    async def green_api_webhook(request: Request, background_tasks: BackgroundTasks) -> JSONResponse:
        if not _authorized(request, settings):
            return JSONResponse({"status": "unauthorized"}, status_code=401)

        try:
            payload = json.loads(await request.body() or b"null")
        except ValueError:
            payload = None

        decision = classify(payload, settings, seen)
        if decision.route is Route.IGNORE:
            # 200 on purpose: Green-API must not retry something we chose to drop.
            logger.debug("ignored reason=%s", decision.reason)
            return JSONResponse({"status": "ignored", "reason": decision.reason})

        background_tasks.add_task(process_message, settings, decision)
        return JSONResponse({"status": "accepted", "route": decision.route.value})

    return app


app = create_app()

# Nebras WhatsApp gateway (Green-API → Nova → FreeLLMAPI)

A small FastAPI service that receives Green-API WhatsApp webhooks, filters them
strictly, and answers through this repo's FreeLLMAPI (`/v1/chat/completions`).
It lives beside the Node server and does not change it.

## What it guarantees

| Problem | Protection |
|---|---|
| Reply loops (the bot answering its own messages) | Only `typeWebhook == "incomingMessageReceived"` is processed. Any `fromMe: true`, any outgoing/status/state webhook, and the instance's own number (`instanceData.wid`) are dropped. |
| Green-API re-sending a slow webhook | The endpoint returns **200 OK immediately**; the model call and the reply run in FastAPI `BackgroundTasks`. Each `idMessage` is processed once (TTL cache). |
| Old backlog replayed after downtime | Messages older than `MAX_MESSAGE_AGE_SECONDS` (default 300) are dropped. |
| Owner's personal number mixed with customers | Numbers in `ADMIN_NUMBERS` never reach Nova or the team. `ADMIN_MODE=admin` gives them a private assistant (`/help`, `/status`); `ADMIN_MODE=ignore` makes the bot ignore them completely. |
| Fake webhook calls | Set `WEBHOOK_TOKEN` = Green-API `webhookUrlToken`; anything without the matching `Authorization: Bearer` is rejected with 401. |
| Groups, media | Only 1:1 chats (`@c.us`) and text messages are answered for now. |

Every ignored webhook still gets `200 {"status":"ignored","reason":...}` so
Green-API does not retry it. Phone numbers are masked in logs.

## Run locally

```bash
cd integrations/whatsapp-gateway
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env        # fill in real values, never commit .env
set -a; . ./.env; set +a
uvicorn app.main:app --port 8000
python -m pytest -q          # 21 tests
```

## Deploy on Render

New **Web Service** from this repo:

- Root directory: `integrations/whatsapp-gateway`
- Build command: `pip install -r requirements.txt`
- Start command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- Health check path: `/health`
- Environment: every variable in `.env.example`, with real values (keep one instance; the duplicate cache is in-process).

Then in the Green-API console set the webhook URL to
`https://<your-service>.onrender.com/webhooks/green-api`, the same
`webhookUrlToken` as `WEBHOOK_TOKEN`, and enable only *incoming messages*
notifications (outgoing ones are ignored anyway, but there is no reason to send them).

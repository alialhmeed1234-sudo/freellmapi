"""Outbound HTTP calls: the LLM (FreeLLMAPI, OpenAI-compatible) and Green-API."""

from __future__ import annotations

import httpx

from .config import Settings


async def chat_completion(settings: Settings, system_prompt: str, user_text: str) -> str:
    """Ask the OpenAI-compatible endpoint for one reply."""
    headers = {"Content-Type": "application/json"}
    if settings.llm_api_key:
        headers["Authorization"] = f"Bearer {settings.llm_api_key}"
    body = {
        "model": settings.llm_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_text},
        ],
    }
    async with httpx.AsyncClient(timeout=settings.llm_timeout_seconds) as client:
        resp = await client.post(f"{settings.llm_base_url}/chat/completions", json=body, headers=headers)
        resp.raise_for_status()
        data = resp.json()
    return str(data["choices"][0]["message"]["content"]).strip()


async def send_whatsapp_text(settings: Settings, chat_id: str, message: str) -> None:
    """Send a text message through Green-API's sendMessage method."""
    url = (
        f"{settings.green_api_base_url}/waInstance{settings.green_api_id_instance}"
        f"/sendMessage/{settings.green_api_token}"
    )
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(url, json={"chatId": chat_id, "message": message})
        resp.raise_for_status()

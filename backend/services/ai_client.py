"""
Shared async text generation. Tries each configured provider in turn:
Groq (GROQ_API_KEY), then Ollama Cloud (OLLAMA_API_KEY), then Google Gemini (GEMINI_API_KEY).
"""
import asyncio

import httpx
import google.generativeai as genai
from config import settings
from services import groq_client

GEMINI_TIMEOUT_SECONDS = 25


async def _ollama(prompt: str, format_json: bool, model: str) -> str:
    payload = {"model": model, "messages": [{"role": "user", "content": prompt}], "stream": False}
    if format_json:
        payload["format"] = "json"
    async with httpx.AsyncClient(verify=True) as client:
        resp = await client.post(
            "https://ollama.com/api/chat",
            json=payload,
            headers={"Authorization": f"Bearer {settings.ollama_api_key.strip()}"},
            timeout=60.0,
        )
        resp.raise_for_status()
        return resp.json().get("message", {}).get("content", "")


async def _gemini(prompt: str, model_name: str) -> str:
    genai.configure(api_key=settings.gemini_api_key.strip())
    # No automatic retries: a used-up quota should fail at once, not stall the request.
    response = await asyncio.wait_for(
        genai.GenerativeModel(model_name).generate_content_async(
            prompt, request_options={"retry": None, "timeout": GEMINI_TIMEOUT_SECONDS}
        ),
        GEMINI_TIMEOUT_SECONDS,
    )
    return (response.text or "").strip()


async def generate_llm_text(
    prompt: str,
    format_json: bool = False,
    ollama_model: str = "nemotron-3-nano:30b",
    gemini_model: str = "gemini-3.5-flash",
) -> str:
    providers = []
    if groq_client.is_configured():
        providers.append(("Groq", lambda: groq_client.groq_generate(prompt, format_json=format_json)))
    if (settings.ollama_api_key or "").strip():
        providers.append(("Ollama", lambda: _ollama(prompt, format_json, ollama_model)))
    if (settings.gemini_api_key or "").strip():
        providers.append(("Gemini", lambda: _gemini(prompt, gemini_model)))

    if not providers:
        raise RuntimeError("No AI key configured (set GROQ_API_KEY, OLLAMA_API_KEY or GEMINI_API_KEY)")

    last_error: Exception | None = None
    for name, call in providers:
        try:
            text = await call()
            if text:
                return text
        except Exception as exc:
            last_error = exc
            print(f"[AI] {name} failed: {type(exc).__name__}: {str(exc)[:200]}")
    raise RuntimeError(f"Every AI provider failed: {last_error}")

"""
Shared async text generation helper: uses Ollama Cloud if OLLAMA_API_KEY is configured,
otherwise falls back cleanly to Google Gemini (GEMINI_API_KEY).
"""
import httpx
import google.generativeai as genai
from config import settings


async def generate_llm_text(
    prompt: str,
    format_json: bool = False,
    ollama_model: str = "nemotron-3-nano:30b",
    gemini_model: str = "gemini-2.5-flash",
) -> str:
    ollama_key = (settings.ollama_api_key or "").strip()
    if ollama_key:
        payload = {
            "model": ollama_model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
        }
        if format_json:
            payload["format"] = "json"
        async with httpx.AsyncClient(verify=True) as client:
            resp = await client.post(
                "https://ollama.com/api/chat",
                json=payload,
                headers={"Authorization": f"Bearer {ollama_key}"},
                timeout=60.0,
            )
            resp.raise_for_status()
            data = resp.json()
            return data.get("message", {}).get("content", "")

    gemini_key = (settings.gemini_api_key or "").strip()
    if gemini_key:
        genai.configure(api_key=gemini_key)
        model = genai.GenerativeModel(gemini_model)
        response = await model.generate_content_async(prompt)
        return (response.text or "").strip()

    raise RuntimeError("No LLM API key configured (OLLAMA_API_KEY or GEMINI_API_KEY missing)")

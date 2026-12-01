"""
Groq text generation (OpenAI-compatible API). https://console.groq.com/docs/api-reference

Free-plan limits are per model, so the second model can answer when the first is limited.
"""
from typing import Callable, Optional

import httpx

from config import settings

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
# Production models, best first. Override the order with GROQ_MODELS="model-a,model-b".
DEFAULT_MODELS = ("openai/gpt-oss-120b", "openai/gpt-oss-20b")
# Free plan: 8,000 tokens per minute per model. A single request must fit under it,
# counting both the prompt and the room reserved for the reply.
REQUEST_TOKEN_BUDGET = 7800
MIN_REPLY_TOKENS = 700
CHARS_PER_TOKEN = 3.5  # deliberately pessimistic for English text


class GroqError(Exception):
    def __init__(self, message: str, quota_exhausted: bool = False):
        super().__init__(message)
        self.quota_exhausted = quota_exhausted


def is_configured() -> bool:
    return bool((settings.groq_api_key or "").strip())


def _models() -> tuple:
    custom = tuple(m.strip() for m in (settings.groq_models or "").split(",") if m.strip())
    return custom or DEFAULT_MODELS


def _payload(model: str, prompt: str, format_json: bool, max_tokens: int) -> dict:
    messages = [{"role": "user", "content": prompt}]
    if format_json:
        # JSON mode only allows objects and some callers expect arrays, so ask in words.
        messages.insert(0, {"role": "system", "content": "Reply with only valid JSON. No markdown and no commentary."})
    payload = {"model": model, "messages": messages, "max_completion_tokens": max_tokens, "temperature": 0.2}
    # Keep the model's reasoning out of the reply. The setting differs per model family.
    if "gpt-oss" in model:
        payload.update(include_reasoning=False, reasoning_effort="low")
    elif "qwen" in model:
        payload.update(reasoning_format="hidden", reasoning_effort="none")
    return payload


async def groq_generate(
    prompt: str,
    format_json: bool = False,
    max_tokens: int = 1500,
    timeout: float = 20.0,
    parse: Optional[Callable] = None,
):
    """
    Returns the reply text, or parse(text) if `parse` is given. A reply that is empty,
    cut off or unparseable counts as a failure, and the next model is tried.
    """
    if not is_configured():
        raise GroqError("GROQ_API_KEY is not set")

    room = REQUEST_TOKEN_BUDGET - int(len(prompt) / CHARS_PER_TOKEN)
    if room < MIN_REPLY_TOKENS:
        raise GroqError("The request is too large for Groq's per-minute token limit")
    max_tokens = min(max_tokens, room)

    headers = {"Authorization": f"Bearer {settings.groq_api_key.strip()}"}
    quota_exhausted = False
    last_error = "no model available"
    async with httpx.AsyncClient(timeout=timeout) as client:
        for model in _models():
            try:
                response = await client.post(GROQ_URL, headers=headers, json=_payload(model, prompt, format_json, max_tokens))
                if response.status_code in (401, 403):
                    raise GroqError(f"Groq rejected the API key (HTTP {response.status_code})")
                if response.status_code != 200:
                    quota_exhausted = quota_exhausted or response.status_code in (413, 429)
                    last_error = f"HTTP {response.status_code}: {response.text[:200]}"
                else:
                    choice = response.json()["choices"][0]
                    text = (choice["message"].get("content") or "").strip()
                    if choice.get("finish_reason") == "length":
                        last_error = "the reply was cut off at the token limit"
                    elif not text:
                        last_error = "empty reply"
                    else:
                        return parse(text) if parse else text
            except GroqError:
                raise
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
            print(f"[Groq] {model} failed: {last_error}")
    raise GroqError(last_error, quota_exhausted)

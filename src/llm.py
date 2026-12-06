"""Gemini JSON client.

One job: send a prompt, get parsed JSON back, retry a little, never log the key.
The model list is configuration-driven because Google retires model ids often.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

import requests

from .config import Settings

ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
RETRY_STATUS = {408, 429, 500, 502, 503, 504}
TIMEOUT = 120


class LLMError(Exception):
    """Provider call failed. The message never contains the key."""


def _extract_text(body: dict[str, Any]) -> str:
    candidates = body.get("candidates") or []
    if not candidates:
        feedback = (body.get("promptFeedback") or {}).get("blockReason")
        raise LLMError(f"no candidates returned (blockReason={feedback})")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    text = "".join(part.get("text", "") for part in parts).strip()
    if not text:
        raise LLMError("empty response text")
    return text


def _parse_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start < 0 or end <= start:
            raise LLMError(f"response is not JSON: {cleaned[:160]!r}")
        payload = json.loads(cleaned[start : end + 1])
    if not isinstance(payload, dict):
        raise LLMError("response JSON is not an object")
    return payload


def generate_json(
    settings: Settings,
    prompt: str,
    system: str,
    *,
    temperature: float = 0.2,
    max_output_tokens: int = 2048,
) -> dict[str, Any]:
    """Call Gemini with JSON mode, then the fallback model if the first fails."""
    key = settings.require_gemini()
    models = [settings.gemini_model]
    if settings.gemini_fallback_model and settings.gemini_fallback_model not in models:
        models.append(settings.gemini_fallback_model)

    errors: list[str] = []
    for model in models:
        url = ENDPOINT.format(model=model)
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "responseMimeType": "application/json",
                "maxOutputTokens": max_output_tokens,
            },
        }
        for attempt in range(3):
            try:
                response = requests.post(
                    url,
                    params={"key": key},
                    json=body,
                    timeout=TIMEOUT,
                    headers={"Content-Type": "application/json"},
                )
            except requests.RequestException as exc:
                errors.append(f"{model}: {type(exc).__name__}")
                time.sleep(1.5 * (attempt + 1))
                continue

            if response.status_code == 200:
                try:
                    return _parse_json(_extract_text(response.json()))
                except (LLMError, json.JSONDecodeError) as exc:
                    errors.append(f"{model}: {exc}")
                    break
            if response.status_code in RETRY_STATUS:
                errors.append(f"{model}: HTTP {response.status_code}")
                time.sleep(1.5 * (attempt + 1))
                continue
            # 400/403/404: retrying the same model is pointless.
            errors.append(f"{model}: HTTP {response.status_code}")
            break

    raise LLMError("; ".join(errors[-4:]) or "unknown provider failure")

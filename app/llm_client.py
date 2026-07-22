"""Small, provider-specific interface for answer generation."""

import os
import json
import re
from typing import Any

import requests
from dotenv import load_dotenv

load_dotenv()  # Never overwrite environment variables supplied by the host.

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
_configured_provider = os.getenv("LLM_PROVIDER", "gemini" if GEMINI_API_KEY else "local").lower()
# Older local .env files may contain a retired provider; default those safely to offline mode.
LLM_PROVIDER = _configured_provider if _configured_provider in {"gemini", "local"} else "local"


class LLMClientError(RuntimeError):
    """An LLM provider could not complete a request."""


def query_gemini(prompt: str, max_tokens: int = 700) -> str:
    if not GEMINI_API_KEY:
        raise LLMClientError("Gemini is not configured. Add GEMINI_API_KEY or use LLM_PROVIDER=local.")

    url = f"https://generativelanguage.googleapis.com/v1/models/{GEMINI_MODEL}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": max_tokens},
    }
    try:
        response = requests.post(url, params={"key": GEMINI_API_KEY}, json=payload, timeout=60)
        response.raise_for_status()
    except requests.RequestException as exc:
        raise LLMClientError("Gemini could not generate an answer. Please try again later.") from exc

    candidates = response.json().get("candidates", [])
    if not candidates:
        raise LLMClientError("Gemini returned no answer.")
    parts = candidates[0].get("content", {}).get("parts", [])
    answer = "".join(part.get("text", "") for part in parts if isinstance(part, dict)).strip()
    if not answer:
        raise LLMClientError("Gemini returned an empty answer.")
    return answer


def query_local(prompt: str, max_tokens: int = 700) -> str:
    """Deterministic offline fallback that keeps the app usable without a key."""
    sources = []
    current = None
    for line in prompt.splitlines():
        if line.startswith("Source: "):
            if current:
                sources.append(current)
            current = {"source": line.removeprefix("Source: ").strip(), "title": "Untitled source", "text": ""}
        elif current and line.startswith("Title: "):
            current["title"] = line.removeprefix("Title: ").strip()
        elif current and line.startswith("Excerpt: "):
            current["text"] = line.removeprefix("Excerpt: ").strip()
    if current:
        sources.append(current)

    if not sources:
        return "No relevant source excerpts were found. Ingest a source and try a more specific question."

    answer = ["### Evidence-based summary", "Local mode is enabled, so this is an extractive summary rather than an LLM-generated answer.", "", "### Relevant evidence"]
    for source in sources[:3]:
        excerpt = source["text"][:500].strip()
        answer.append(f"- **{source['title']}** — {excerpt}")
    answer.extend(["", "### Sources"])
    answer.extend(f"- {source['source']}" for source in sources[:3])
    return "\n".join(answer)


def query_llm(prompt: str, max_tokens: int = 700) -> str:
    if LLM_PROVIDER == "local":
        return query_local(prompt, max_tokens)
    if LLM_PROVIDER == "gemini":
        return query_gemini(prompt, max_tokens)
    raise LLMClientError("Unsupported LLM provider configuration.")


def query_structured(prompt: str, fallback: dict[str, Any], max_tokens: int = 500) -> dict[str, Any]:
    """Ask the configured LLM for JSON, retaining a safe local fallback on malformed output."""
    instruction = (
        "Return only one valid JSON object. Do not use markdown fences or add commentary. "
        f"The required shape is: {json.dumps(fallback)}\n\n{prompt}"
    )
    try:
        raw = query_llm(instruction, max_tokens=max_tokens).strip()
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE).strip()
        result = json.loads(raw)
        if not isinstance(result, dict):
            return fallback
        # Do not let an LLM add arbitrary fields to internal workflow state.
        return {key: result.get(key, value) for key, value in fallback.items()}
    except (LLMClientError, json.JSONDecodeError, TypeError, ValueError):
        return fallback

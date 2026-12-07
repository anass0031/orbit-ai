"""Local LLM through Ollama (free, the data never leaves the machine). JSON-mode chat, temperature 0."""
from __future__ import annotations

import json
import time

import httpx

from app.core.config import get_settings
from app.core.errors import OrbitError, ServiceUnavailable


class LlmUnavailable(ServiceUnavailable):
    code = "llm_unavailable"


class LlmBadOutput(OrbitError):
    status_code = 502
    code = "llm_bad_output"


def status() -> dict:
    s = get_settings()
    try:
        r = httpx.get(f"{s.ollama_url.rstrip('/')}/api/tags", timeout=4)
        r.raise_for_status()
        models = [m["name"] for m in r.json().get("models", [])]
    except Exception as exc:  # noqa: BLE001 - reported as a status, never raised
        return {"reachable": False, "url": s.ollama_url, "model": s.ollama_model, "model_available": False, "models": [],
                "error": f"Ollama is not reachable at {s.ollama_url} ({type(exc).__name__}). Start it with `ollama serve`."}
    available = s.ollama_model in models or f"{s.ollama_model}:latest" in models
    return {"reachable": True, "url": s.ollama_url, "model": s.ollama_model, "model_available": available, "models": models,
            "error": None if available else f"The model {s.ollama_model} is not installed. Run `ollama pull {s.ollama_model}`."}


def chat_json(system: str, user: str) -> tuple[dict, dict]:
    """→ (parsed JSON object, call info {model, ms, tokens}). Raises LlmUnavailable / LlmBadOutput."""
    s = get_settings()
    # think=False: reasoning models (qwen3) answer directly; ignored by models without a thinking mode
    body = {"model": s.ollama_model, "stream": False, "format": "json", "think": False,
            "options": {"temperature": 0, "num_ctx": 8192},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    t0 = time.perf_counter()
    try:
        r = httpx.post(f"{s.ollama_url.rstrip('/')}/api/chat", json=body, timeout=s.ollama_timeout_s)
    except httpx.TimeoutException as exc:
        raise LlmUnavailable(f"The local model did not answer within {s.ollama_timeout_s} s") from exc
    except httpx.HTTPError as exc:
        raise LlmUnavailable(f"Ollama is not reachable at {s.ollama_url}. Start it with `ollama serve`.") from exc
    if r.status_code == 404:
        raise LlmUnavailable(f"The model {s.ollama_model} is not installed in Ollama. Run `ollama pull {s.ollama_model}`.")
    if r.status_code >= 400:
        raise LlmUnavailable(f"Ollama returned HTTP {r.status_code}: {r.text[:200]}")
    data = r.json()
    content = (data.get("message") or {}).get("content", "")
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError as exc:
        raise LlmBadOutput("The model did not return valid JSON") from exc
    if not isinstance(parsed, dict):
        raise LlmBadOutput("The model returned JSON that is not an object")
    return parsed, {"model": data.get("model", s.ollama_model), "ms": int((time.perf_counter() - t0) * 1000),
                    "prompt_tokens": data.get("prompt_eval_count"), "output_tokens": data.get("eval_count")}

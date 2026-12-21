"""Unified local LLM client supporting Ollama, OpenAI-compatible servers, and disabled mode."""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

from focus_cockpit.config import LLMConfig

logger = logging.getLogger(__name__)


def resolve_llm_api_key(llm: LLMConfig) -> str | None:
    """Resolve optional API key from FOCUS_COCKPIT_LLM_API_KEY or llm.api_key_env."""
    direct = os.environ.get("FOCUS_COCKPIT_LLM_API_KEY", "").strip()
    if direct:
        return direct
    env_name = llm.api_key_env.strip()
    if env_name:
        val = os.environ.get(env_name, "").strip()
        if val:
            return val
    return None


def _openai_endpoint(base_url: str, path: str) -> str:
    base = base_url.rstrip("/")
    suffix = path.lstrip("/")
    return f"{base}/{suffix}" if base.endswith("/v1") else f"{base}/v1/{suffix}"


def _build_request_headers(llm: LLMConfig) -> dict[str, str]:
    api_key = resolve_llm_api_key(llm)
    if api_key:
        return {"Authorization": f"Bearer {api_key}"}
    return {}


async def _post_json(
    client: httpx.AsyncClient,
    url: str,
    body: dict[str, Any],
    headers: dict[str, str],
) -> httpx.Response:
    if headers:
        return await client.post(url, json=body, headers=headers)
    return await client.post(url, json=body)


def _extract_response_content(provider: str, data: Any) -> str | None:
    try:
        if provider == "ollama":
            raw = data["message"]["content"]
        else:
            raw = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return None
    return raw if isinstance(raw, str) else None


async def chat_json(
    llm: LLMConfig,
    messages: list[dict[str, str]],
) -> str | None:
    """Send a chat request expecting JSON output; returns raw text or None on failure/disabled."""
    if llm.provider == "disabled":
        return None

    base = llm.base_url.rstrip("/")
    if not base or not llm.model:
        logger.warning(
            "LLM misconfigured (provider=%s, base_url=%r, model=%r); falling back.",
            llm.provider,
            llm.base_url,
            llm.model,
        )
        return None

    headers = _build_request_headers(llm)

    if llm.provider == "ollama":
        url = f"{base}/api/chat"
        options: dict[str, Any] = {"temperature": llm.temperature}
        if llm.max_tokens is not None:
            options["num_predict"] = llm.max_tokens
        body: dict[str, Any] = {
            "model": llm.model,
            "messages": messages,
            "stream": False,
            "options": options,
        }
        if llm.json_mode:
            body["format"] = "json"
        if llm.disable_thinking:
            body["think"] = False
    else:
        url = _openai_endpoint(base, "chat/completions")
        body = {
            "model": llm.model,
            "messages": messages,
            "temperature": llm.temperature,
        }
        if llm.max_tokens is not None:
            body["max_tokens"] = llm.max_tokens
        if llm.json_mode:
            body["response_format"] = {"type": "json_object"}

    try:
        async with httpx.AsyncClient(timeout=llm.timeout_seconds) as client:
            response = await _post_json(client, url, body, headers)
            # Some OpenAI-compatible servers (e.g. mlx_lm.server, older llama.cpp)
            # reject response_format={"type": "json_object"} with 400/422.
            if (
                llm.provider != "ollama"
                and response.status_code in (400, 422)
                and "response_format" in body
            ):
                fallback_body = dict(body)
                fallback_body.pop("response_format", None)
                logger.info(
                    "LLM endpoint %s rejected response_format (HTTP %s); retrying without it.",
                    url,
                    response.status_code,
                )
                response = await _post_json(client, url, fallback_body, headers)
            response.raise_for_status()
            data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning(
            "Local LLM call failed (provider=%s, model=%s, url=%s): %s",
            llm.provider,
            llm.model,
            url,
            exc,
        )
        return None

    content = _extract_response_content(llm.provider, data)
    if content is None:
        logger.warning(
            "Local LLM returned unexpected payload shape (provider=%s, model=%s).",
            llm.provider,
            llm.model,
        )
    return content


async def probe_llm(llm: LLMConfig, *, timeout_seconds: float = 4.0) -> dict[str, Any]:
    """Probe the configured LLM endpoint and report reachability and model availability."""
    if llm.provider == "disabled":
        return {
            "status": "disabled",
            "reachable": False,
            "provider": "disabled",
            "base_url": "",
            "model": "",
            "model_available": False,
            "models": [],
            "detail": "LLM disabled; deterministic classifier active.",
        }

    base = llm.base_url.rstrip("/")
    if not base:
        return {
            "status": "error",
            "reachable": False,
            "provider": llm.provider,
            "base_url": "",
            "model": llm.model,
            "model_available": False,
            "models": [],
            "detail": "LLM base_url is empty.",
        }

    url = f"{base}/api/tags" if llm.provider == "ollama" else _openai_endpoint(base, "models")
    headers = _build_request_headers(llm)

    try:
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            response = await client.get(url, headers=headers) if headers else await client.get(url)
            response.raise_for_status()
            data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        return {
            "status": "unreachable",
            "reachable": False,
            "provider": llm.provider,
            "base_url": llm.base_url,
            "model": llm.model,
            "model_available": False,
            "models": [],
            "detail": f"Cannot reach {url}: {exc}",
        }

    models: list[str] = []
    if llm.provider == "ollama" and isinstance(data, dict):
        for entry in data.get("models") or []:
            if isinstance(entry, dict) and entry.get("name"):
                models.append(str(entry["name"]))
    elif isinstance(data, dict):
        for entry in data.get("data") or []:
            if isinstance(entry, dict) and entry.get("id"):
                models.append(str(entry["id"]))

    target = llm.model.strip()
    model_available = target in models or (
        llm.provider == "ollama"
        and ":" not in target
        and any(m.startswith(f"{target}:") for m in models)
    )
    if not models and llm.provider != "ollama":
        # Some OpenAI-compatible servers return empty model lists even when serving one model.
        status = "ok"
        detail = f"Reachable at {base} (no models listed by /models)."
    elif model_available:
        status = "ok"
        detail = f"Model '{target}' is ready at {base}."
    else:
        status = "model_missing"
        detail = (
            f"Server reachable at {base}, but model '{target}' not found "
            f"(available: {', '.join(models[:8]) or 'none'})."
        )

    return {
        "status": status,
        "reachable": True,
        "provider": llm.provider,
        "base_url": llm.base_url,
        "model": target,
        "model_available": model_available,
        "models": models[:25],
        "detail": detail,
    }

import copy
import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Optional

# Cloudflare (and similar) often return HTTP 403 "error code: 1010" for the default
# Python-urllib User-Agent (browser integrity / bot heuristics). Use an explicit app UA.
_DEFAULT_UA = "GAIA-alpha/0.2 (QGIS plugin; OpenAI-compatible chat client)"


class AiClientError(Exception):
    pass


@dataclass
class ToolCall:
    id: str
    name: str
    arguments_json: str


@dataclass
class ChatResult:
    """Parsed assistant message from an OpenAI-compatible chat/completions response."""

    assistant_message: dict[str, Any]
    tool_calls: list[ToolCall]


def _normalize_messages_for_payload(
    messages: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return a deep copy safe to JSON-encode (some APIs are picky about extra keys)."""
    return copy.deepcopy(messages)


def chat_completion(
    url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    tools: Optional[list[dict[str, Any]]] = None,
    timeout: int = 120,
    provider: str = "OpenAI",
) -> ChatResult:
    payload: dict[str, Any] = {
        "model": model,
        "messages": _normalize_messages_for_payload(messages),
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    data = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
        "User-Agent": _DEFAULT_UA,
    }
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"

    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")
        if e.code == 429:
            raise AiClientError(
                "Rate limit reached — your API quota has been exceeded. "
                "Please wait a moment and try again, or check your plan "
                "and billing details with your provider."
            ) from e
        raise AiClientError(f"HTTP {e.code}: {detail or e.reason}") from e
    except urllib.error.URLError as e:
        raise AiClientError(str(e.reason if hasattr(e, "reason") else e)) from e

    try:
        parsed = json.loads(body)
    except json.JSONDecodeError as e:
        raise AiClientError("Response was not valid JSON.") from e

    try:
        choice = parsed["choices"][0]
        msg = choice["message"]
    except (KeyError, IndexError, TypeError) as e:
        raise AiClientError(f"Unexpected API response shape: {body[:500]}") from e

    if not isinstance(msg, dict):
        raise AiClientError("Assistant message was not an object.")

    assistant_message = copy.deepcopy(msg)
    if "role" not in assistant_message:
        assistant_message["role"] = "assistant"

    tool_calls: list[ToolCall] = []
    raw_tcs = assistant_message.get("tool_calls") or []
    if isinstance(raw_tcs, list):
        for tc in raw_tcs:
            if not isinstance(tc, dict):
                continue
            tid = str(tc.get("id") or "")
            func = tc.get("function")
            if not isinstance(func, dict):
                continue
            name = str(func.get("name") or "")
            args = func.get("arguments", "")
            if isinstance(args, dict):
                args = json.dumps(args, ensure_ascii=False)
            elif args is None:
                args = "{}"
            else:
                args = str(args)
            tool_calls.append(ToolCall(id=tid, name=name, arguments_json=args))

    return ChatResult(assistant_message=assistant_message, tool_calls=tool_calls)

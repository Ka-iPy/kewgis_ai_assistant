import copy
import json
import socket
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


# ---------------------------------------------------------------------------
# HTTP helper (shared by both providers)
# ---------------------------------------------------------------------------

def _http_post(url: str, headers: dict[str, str], data: bytes, timeout: int) -> str:
    """Send a POST request and return the response body as a string."""
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")
        if e.code == 429:
            raise AiClientError(
                "Rate limit reached — your API quota has been exceeded. "
                "Please wait a moment and try again, or check your plan "
                "and billing details with your provider."
            ) from e
        raise AiClientError(f"HTTP {e.code}: {detail or e.reason}") from e
    except (TimeoutError, socket.timeout) as e:
        raise AiClientError(
            "Request timed out — the API server took too long to respond. "
            "This can happen with large conversations or when the server "
            "is under heavy load. Please try again."
        ) from e
    except ConnectionError as e:
        raise AiClientError(
            f"Connection error — could not reach the API server: {e}"
        ) from e
    except urllib.error.URLError as e:
        raise AiClientError(str(e.reason if hasattr(e, "reason") else e)) from e


# ---------------------------------------------------------------------------
# Anthropic / Claude adapter
# ---------------------------------------------------------------------------

_ANTHROPIC_API_VERSION = "2023-06-01"
_ANTHROPIC_MAX_TOKENS = 4096


def _openai_tools_to_anthropic(
    tools: Optional[list[dict[str, Any]]],
) -> Optional[list[dict[str, Any]]]:
    """Convert OpenAI-format tool schemas to Anthropic format.

    OpenAI uses ``function.parameters``; Anthropic uses ``input_schema``.
    """
    if not tools:
        return None
    converted: list[dict[str, Any]] = []
    for t in tools:
        func = t.get("function", {})
        converted.append({
            "name": func.get("name", ""),
            "description": func.get("description", ""),
            "input_schema": func.get("parameters", {"type": "object", "properties": {}}),
        })
    return converted


def _openai_messages_to_anthropic(
    messages: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]]]:
    """Convert OpenAI-format messages to Anthropic format.

    Returns (system_prompt, anthropic_messages).

    Key differences handled:
      - ``system`` role → extracted to top-level ``system`` field
      - ``tool`` role → merged into preceding ``user`` turn as ``tool_result`` content block
      - ``assistant`` messages with ``tool_calls`` → ``tool_use`` content blocks
    """
    system_parts: list[str] = []
    anthropic_msgs: list[dict[str, Any]] = []

    i = 0
    while i < len(messages):
        msg = messages[i]
        role = msg.get("role", "")

        if role == "system":
            content = msg.get("content", "")
            if isinstance(content, str) and content.strip():
                system_parts.append(content.strip())
            i += 1
            continue

        if role == "user":
            content = msg.get("content", "")
            if isinstance(content, str):
                anthropic_msgs.append({"role": "user", "content": content})
            else:
                anthropic_msgs.append({"role": "user", "content": content})
            i += 1
            continue

        if role == "assistant":
            content_blocks: list[dict[str, Any]] = []

            # Add text content if present
            text = msg.get("content")
            if isinstance(text, str) and text.strip():
                content_blocks.append({"type": "text", "text": text.strip()})

            # Convert tool_calls → tool_use content blocks
            raw_tcs = msg.get("tool_calls") or []
            for tc in raw_tcs:
                if not isinstance(tc, dict):
                    continue
                func = tc.get("function", {})
                args_raw = func.get("arguments", "{}")
                try:
                    args = json.loads(args_raw) if isinstance(args_raw, str) else args_raw
                except json.JSONDecodeError:
                    args = {}
                if not isinstance(args, dict):
                    args = {}
                content_blocks.append({
                    "type": "tool_use",
                    "id": str(tc.get("id", "")),
                    "name": str(func.get("name", "")),
                    "input": args,
                })

            if content_blocks:
                anthropic_msgs.append({"role": "assistant", "content": content_blocks})
            i += 1
            continue

        if role == "tool":
            # Anthropic wants tool results inside a *user* message as tool_result blocks.
            # Collect consecutive tool messages into one user message.
            tool_result_blocks: list[dict[str, Any]] = []
            while i < len(messages) and messages[i].get("role") == "tool":
                tmsg = messages[i]
                tool_result_blocks.append({
                    "type": "tool_result",
                    "tool_use_id": str(tmsg.get("tool_call_id", "")),
                    "content": str(tmsg.get("content", "")),
                })
                i += 1
            anthropic_msgs.append({"role": "user", "content": tool_result_blocks})
            continue

        # Unknown role — skip
        i += 1

    return "\n\n".join(system_parts), anthropic_msgs


def _chat_completion_anthropic(
    url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    tools: Optional[list[dict[str, Any]]] = None,
    timeout: int = 120,
) -> ChatResult:
    """Send a chat completion request to the Anthropic Messages API."""
    system_prompt, anthropic_messages = _openai_messages_to_anthropic(
        copy.deepcopy(messages)
    )

    payload: dict[str, Any] = {
        "model": model,
        "max_tokens": _ANTHROPIC_MAX_TOKENS,
        "messages": anthropic_messages,
    }

    # --- Prompt caching ---
    # Mark the system prompt block for caching (cache_control requires the
    # structured block format, not a plain string).
    # The system prompt is large and identical across turns, making it an
    # ideal cache target (90% input-token cost reduction on cache hits).
    if system_prompt:
        payload["system"] = [
            {
                "type": "text",
                "text": system_prompt,
                "cache_control": {"type": "ephemeral"},
            }
        ]

    anthropic_tools = _openai_tools_to_anthropic(tools)
    if anthropic_tools:
        # Mark the *last* tool for caching — Anthropic caches the prefix up
        # to and including the marked block, so this covers all tools.
        anthropic_tools[-1]["cache_control"] = {"type": "ephemeral"}
        payload["tools"] = anthropic_tools

    data = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
        "User-Agent": _DEFAULT_UA,
        "x-api-key": api_key.strip(),
        "anthropic-version": _ANTHROPIC_API_VERSION,
    }

    body = _http_post(url, headers, data, timeout)

    try:
        parsed = json.loads(body)
    except json.JSONDecodeError as e:
        raise AiClientError("Response was not valid JSON.") from e

    # --- Parse Anthropic response into unified ChatResult ---
    # Anthropic returns: { "content": [...blocks...], "stop_reason": "end_turn"|"tool_use", ... }
    content_blocks = parsed.get("content")
    if not isinstance(content_blocks, list):
        raise AiClientError(f"Unexpected Anthropic response shape: {body[:500]}")

    # Extract text and tool_use blocks
    text_parts: list[str] = []
    tool_calls: list[ToolCall] = []
    # Build OpenAI-compatible tool_calls list for the assistant_message
    openai_tool_calls: list[dict[str, Any]] = []

    for block in content_blocks:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "text":
            t = block.get("text", "")
            if isinstance(t, str) and t.strip():
                text_parts.append(t.strip())
        elif btype == "tool_use":
            tid = str(block.get("id", ""))
            name = str(block.get("name", ""))
            inp = block.get("input", {})
            args_json = json.dumps(inp, ensure_ascii=False) if isinstance(inp, dict) else str(inp)
            tool_calls.append(ToolCall(id=tid, name=name, arguments_json=args_json))
            # Also build OpenAI-format tool_calls for the assistant_message dict
            openai_tool_calls.append({
                "id": tid,
                "type": "function",
                "function": {"name": name, "arguments": args_json},
            })

    # Build OpenAI-compatible assistant_message dict so ai_dock.py works unchanged
    assistant_message: dict[str, Any] = {
        "role": "assistant",
        "content": "\n\n".join(text_parts) if text_parts else None,
    }
    if openai_tool_calls:
        assistant_message["tool_calls"] = openai_tool_calls

    return ChatResult(assistant_message=assistant_message, tool_calls=tool_calls)


# ---------------------------------------------------------------------------
# OpenAI / Gemini handler (original)
# ---------------------------------------------------------------------------

def _chat_completion_openai(
    url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    tools: Optional[list[dict[str, Any]]] = None,
    timeout: int = 120,
) -> ChatResult:
    """Send a chat completion request to an OpenAI-compatible endpoint."""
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

    body = _http_post(url, headers, data, timeout)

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


# ---------------------------------------------------------------------------
# Public entry point — routes to the right provider backend
# ---------------------------------------------------------------------------

def chat_completion(
    url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    tools: Optional[list[dict[str, Any]]] = None,
    timeout: int = 120,
    provider: str = "OpenAI",
) -> ChatResult:
    if provider == "Claude":
        return _chat_completion_anthropic(url, api_key, model, messages, tools, timeout)
    return _chat_completion_openai(url, api_key, model, messages, tools, timeout)

import json
import urllib.error
import urllib.request
from typing import Any

# Cloudflare (and similar) often returns HTTP 403 "error code: 1010" for the default
# Python-urllib User-Agent (browser integrity / bot heuristics). Use an explicit app UA.
_DEFAULT_UA = "KewGIS-AI-Assistant/0.1 (QGIS plugin; OpenAI-compatible chat client)"


class AiClientError(Exception):
    pass


def chat_completion(
    url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, str]],
    timeout: int = 120,
) -> str:
    payload: dict[str, Any] = {"model": model, "messages": messages}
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
        raise AiClientError(f"HTTP {e.code}: {detail or e.reason}") from e
    except urllib.error.URLError as e:
        raise AiClientError(str(e.reason if hasattr(e, "reason") else e)) from e

    try:
        parsed = json.loads(body)
    except json.JSONDecodeError as e:
        raise AiClientError("Response was not valid JSON.") from e

    try:
        return parsed["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError, TypeError) as e:
        raise AiClientError(f"Unexpected API response shape: {body[:500]}") from e

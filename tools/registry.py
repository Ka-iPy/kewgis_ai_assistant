"""ToolRegistry — singleton that manages OpenAI-compatible tool definitions and dispatches calls."""

from __future__ import annotations

import json
import traceback
from typing import Any, Callable


class ToolRegistry:
    """Manages available AI tools and routes execution seamlessly."""

    def __init__(self):
        self.tools: list[dict[str, Any]] = []
        self.handlers: dict[str, Callable] = {}

    def register(self, name: str, description: str, parameters: dict) -> Callable:
        """Decorator to register a function as an OpenAI-compatible tool."""

        def decorator(func: Callable):
            schema = {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description,
                    "parameters": parameters,
                },
            }
            self.tools.append(schema)
            self.handlers[name] = func
            return func

        return decorator

    def execute(self, name: str, args: dict[str, Any], iface) -> str:
        """Executes a tool by name and safely handles exceptions."""
        if name not in self.handlers:
            return json.dumps({"ok": False, "error": f"Unknown tool: {name}"})

        try:
            result = self.handlers[name](iface, args)
            return json.dumps(result, ensure_ascii=False)
        except ValueError as e:
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)
        except Exception as e:
            tb = traceback.format_exc()
            return json.dumps(
                {
                    "ok": False,
                    "error": f"Internal Tool Error: {str(e)}",
                    "traceback": tb,
                },
                ensure_ascii=False,
            )


# Module-level singleton — every tools sub-module imports and decorates with this.
registry = ToolRegistry()

"""ToolRegistry — singleton that manages OpenAI-compatible tool definitions and dispatches calls."""

from __future__ import annotations

import json
import traceback
from typing import Any, Callable


# Only inspections may preserve the previous undo target without installing an inverse.
_INSPECTIONS = {
    "qgis_get_features", "qgis_get_selected_features", "qgis_list_layers", "qgis_get_layer_info",
    "qgis_geometry_info", "qgis_layer_stats", "qgis_get_log_messages", "qgis_introspect",
    "qgis_list_widgets", "qgis_ui_state", "qgis_search_algorithms", "qgis_list_actions",
    "web_search", "geoai_vlm_query", "qgis_revert_last_action", "qgis_plan_and_execute",
}


def normalize_result(result):
    if not isinstance(result, dict):
        return {"ok": False, "error": "Invalid tool response"}
    success = result.get("ok", result.get("status") == "ok") is True
    if result.get("status") in ("error", "failed", "partial", "canceled", "cancelled") or result.get("error"):
        success = False
    result = dict(result, ok=success)
    if not success and not result.get("error"):
        result["error"] = result.get("message") or "Tool did not confirm success"
    return result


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
            from .state import tracker
            version = tracker.version
            result = normalize_result(self.handlers[name](iface, args))
            discovery = name == "qgis_run_arcgeek_tool" and not args.get("parameters")
            if result["ok"] and name not in _INSPECTIONS and not discovery and version == tracker.version:
                tracker.clear()
            if tracker.latest and version != tracker.version:
                result["undo_available"] = tracker.latest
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

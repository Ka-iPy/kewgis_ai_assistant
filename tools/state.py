"""State tracking (ActionTracker for undo) and WorkflowAgent for multi-step plans."""

from __future__ import annotations

import json
import math

from .background import run_io

# Action Tracker (undo support)
# =====================================================================


class ActionTracker:
    """Keep verified inverses only for consecutive undoable operations."""

    def __init__(self):
        self.history = []
        self.version = 0

    def clear(self):
        self.history.clear()
        self.version += 1

    def push(self, label, revert, *args):
        self.history.append((label, revert, args))
        del self.history[:-50]
        self.version += 1

    @property
    def latest(self):
        return self.history[-1][0] if self.history else None

    def pop_and_undo(self):
        if not self.history:
            return False, "No reversible Gaia action in the current project."
        label, revert, args = self.history[-1]
        try:
            revert(*args)
        except Exception as exc:
            return False, f"Could not undo {label}: {exc}"
        self.history.pop()
        self.version += 1
        return True, f"Reverted {label}."


tracker = ActionTracker()


# =====================================================================
# Script Tracker (record executed code)
# =====================================================================


class ScriptTracker:
    """Helper to store executed Python scripts for user review."""

    def __init__(self):
        self.scripts: list[dict[str, str]] = []

    def add_script(self, code: str, description: str = ""):
        from datetime import datetime

        self.scripts.append(
            {
                "timestamp": datetime.now().strftime("%H:%M:%S"),
                "code": code,
                "description": description,
            }
        )

    def clear(self):
        self.scripts.clear()

    def get_scripts(self) -> list[dict[str, str]]:
        return self.scripts


script_tracker = ScriptTracker()

MAX_STEPS = 8


_LAYER_OUTPUTS = {
    "geoai_detect_trees",
    "geoai_detect_water",
    "geoai_segment",
    "geoai_fetch_satellite_imagery",
    "qgis_buffer_layer",
    "qgis_intersection",
    "qgis_erase",
    "qgis_clip",
    "qgis_dissolve",
    "qgis_merge_layers",
    "qgis_reproject_layer",
    "qgis_extract_by_expression",
    "qgis_create_memory_layer",
    "qgis_raster_calculator",
    "qgis_clip_raster",
    "qgis_warp_raster",
}


def _validate_value(value, spec, location):
    """Check nested fields, arrays, enums and bounds before the first edit."""
    kind = spec.get("type")
    actual = {
        str: "string",
        list: "array",
        dict: "object",
        bool: "boolean",
        int: "integer",
        float: "number",
        type(None): "null",
    }.get(type(value))
    kinds = kind if isinstance(kind, list) else [kind]
    if kind and actual not in kinds and not (actual == "integer" and "number" in kinds):
        raise ValueError(f"Invalid type for {location}")
    if "enum" in spec and value not in spec["enum"]:
        raise ValueError(f"Invalid value for {location}")
    if actual in ("integer", "number"):
        if (
            not math.isfinite(value)
            or value < spec.get("minimum", -math.inf)
            or value > spec.get("maximum", math.inf)
        ):
            raise ValueError(f"Invalid number for {location}")
    if actual == "array":
        if not spec.get("minItems", 0) <= len(value) <= spec.get("maxItems", math.inf):
            raise ValueError(f"Invalid number of items for {location}")
        for i, item in enumerate(value):
            _validate_value(item, spec.get("items", {}), f"{location}[{i}]")
    if actual == "object":
        missing = set(spec.get("required", ())) - set(value)
        if missing:
            raise ValueError(f"Missing arguments for {location}: {sorted(missing)}")
        properties = spec.get("properties", {})
        additional = spec.get("additionalProperties", True)
        for name, item in value.items():
            rule = properties.get(name, additional)
            if rule is False:
                raise ValueError(f"Unknown argument {name} for {location}")
            if isinstance(rule, dict):
                _validate_value(item, rule, f"{location}.{name}")


def _check_output(tool, result):
    if not result["ok"] or tool not in _LAYER_OUTPUTS:
        return result
    if result.get("no_detections") and result.get("features") == 0:
        return result
    from qgis.core import QgsProject

    key = result.get("layer_id")
    layer = QgsProject.instance().mapLayer(key) if isinstance(key, str) else None
    if layer is None or not layer.isValid():
        return dict(result, ok=False, error="The expected output layer was not registered")
    return result


class WorkflowAgent:
    """Validate complete plans before applying any step. Never replay completed edits."""

    def __init__(self, iface, url, api_key, model, provider="OpenAI"):
        from . import TOOLS

        self.iface = iface
        self.url = url
        self.api_key = api_key
        self.model = model
        self.provider = provider
        self.schemas = {
            item["function"]["name"]: item["function"]["parameters"]
            for item in TOOLS
            if item["function"]["name"] != "qgis_plan_and_execute"
        }

    def _request(self, instruction, payload):
        from ..ai_client import chat_completion

        messages = [
            {"role": "system", "content": instruction},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ]
        response = run_io(
            chat_completion, self.url, self.api_key, self.model, messages, provider=self.provider
        )
        content = response.assistant_message.get("content") or ""
        return content.strip()

    def plan(self, goal, context):
        text = self._request(
            f"Return only a JSON list of 1 to {MAX_STEPS} steps with tool, args and description. "
            "Choose only from the given tool schemas. Provide concrete output layer names "
            "for later steps. Do not include the planning tool.",
            {"goal": goal, "context": context, "tools": self.schemas},
        )
        return json.loads(text)

    def validate(self, steps):
        if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
            raise ValueError(f"Plan must contain 1 to {MAX_STEPS} steps")
        for step in steps:
            if not isinstance(step, dict) or step.get("tool") not in self.schemas:
                raise ValueError("Unknown or recursive tool in plan")
            schema = self.schemas[step["tool"]]
            args = step.get("args", {})
            if not isinstance(args, dict):
                raise ValueError("Each step requires an arguments object")
            _validate_value(args, dict(schema, additionalProperties=False), step["tool"])

    def execute_step(self, step):
        from . import execute_tool

        return json.loads(execute_tool(step["tool"], step.get("args", {}), self.iface))

    def verify(self, goal, history):
        text = self._request(
            "Return only true or false. Did these completed actions achieve the goal?",
            {"goal": goal, "history": history},
        )
        return text.lower() == "true"

    def run(self, goal, context):
        from .registry import normalize_result
        from .run_context import is_cancel_requested, pump_gui_events

        history = []
        try:
            steps = self.plan(goal, context)
            self.validate(steps)
            for position, step in enumerate(steps):
                pump_gui_events()
                if is_cancel_requested():
                    raise ValueError("Cancelled by user.")
                result = _check_output(step["tool"], normalize_result(self.execute_step(step)))
                history.append({"step": step, "result": result})
                if result.get("no_detections") and position + 1 < len(steps):
                    raise ValueError("No detections. No layer was created for the remaining steps.")
                if not result["ok"]:
                    raise ValueError(f"{step['tool']} failed: {result['error']}")
            if is_cancel_requested() or not self.verify(goal, history) or is_cancel_requested():
                raise ValueError("Workflow completion was not confirmed")
            return {"ok": True, "steps": history}
        except Exception as exc:
            return {
                "ok": False,
                "error": str(exc),
                "history": history,
                "completed_steps": sum(item["result"]["ok"] for item in history),
            }

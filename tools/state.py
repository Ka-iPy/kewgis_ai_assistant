"""State tracking (ActionTracker for undo) and WorkflowAgent for multi-step plans."""

from __future__ import annotations

import concurrent.futures
import json
from typing import Any, Callable, TypeVar

_T = TypeVar("_T")
_HTTP_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=2)


def _run_llm_off_gui(fn: Callable[..., _T], *args: Any, timeout: int = 180) -> _T:
    """Run blocking LLM HTTP off the QGIS GUI thread."""
    future = _HTTP_EXECUTOR.submit(fn, *args)
    return future.result(timeout=timeout)


# =====================================================================
# Action Tracker (undo support)
# =====================================================================


class ActionTracker:
    """Helper to track state for undo operations."""

    def __init__(self):
        self.history: list[tuple[Any, tuple[Any, ...], dict[str, Any]]] = []
        self._is_undoing = False

    def push(self, revert_func: Any, *args: Any, **kwargs: Any) -> None:
        if self._is_undoing:
            return
        self.history.append((revert_func, args, kwargs))

    def pop_and_undo(self) -> tuple[bool, str]:
        if not self.history:
            return False, "Nothing to revert."
        self._is_undoing = True
        revert_func, args, kwargs = self.history.pop()
        try:
            revert_func(*args, **kwargs)
            return True, "Last action successfully reverted."
        except Exception as e:
            return False, f"Revert failed: {str(e)}"
        finally:
            self._is_undoing = False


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
MAX_RETRIES = 2


# =====================================================================
# Workflow Agent
# =====================================================================


class WorkflowAgent:
    def __init__(self, iface, url, api_key, model):
        self.iface = iface
        self.url = url
        self.api_key = api_key
        self.model = model

    def _plan_llm(self, goal: str, context: str):
        from ..ai_client import chat_completion

        system_prompt = (
            "You are a GIS planner. Break the goal into steps using available tools. "
            "Return JSON list of steps: [{tool, args, description}]"
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"Goal: {goal}\nContext: {context}"},
        ]
        return chat_completion(self.url, self.api_key, self.model, messages)

    def plan(self, goal: str, context: str) -> list:
        result = _run_llm_off_gui(self._plan_llm, goal, context)
        try:
            return json.loads(result.assistant_message.get("content", "[]"))
        except Exception:
            return []

    def execute_step(self, step: dict) -> dict:
        from . import execute_tool

        tool = step.get("tool")
        args = step.get("args", {})
        return json.loads(execute_tool(tool, args, self.iface))

    def _verify_llm(self, goal: str, history: list):
        from ..ai_client import chat_completion

        system_prompt = (
            "You are a GIS QA system. Answer ONLY true or false. "
            "Did the steps achieve the goal?"
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps({"goal": goal, "history": history})},
        ]
        return chat_completion(self.url, self.api_key, self.model, messages)

    def verify(self, goal: str, history: list) -> bool:
        result = _run_llm_off_gui(self._verify_llm, goal, history)
        return "true" in result.assistant_message.get("content", "false").lower()

    def _replan_llm(self, goal: str, history: list):
        from ..ai_client import chat_completion

        system_prompt = (
            "Previous plan failed. Generate a corrected plan. Return JSON list of steps."
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps({"goal": goal, "history": history})},
        ]
        return chat_completion(self.url, self.api_key, self.model, messages)

    def replan(self, goal: str, history: list) -> list:
        result = _run_llm_off_gui(self._replan_llm, goal, history)
        try:
            return json.loads(result.assistant_message.get("content", "[]"))
        except Exception:
            return []

    def run(self, goal: str, context: str) -> dict:
        from .run_context import is_cancel_requested, pump_gui_events

        history = []
        plan = self.plan(goal, context)
        if not plan:
            return {"ok": False, "error": "Planning failed"}

        for attempt in range(MAX_RETRIES):
            for step in plan[:MAX_STEPS]:
                if is_cancel_requested():
                    return {"ok": False, "error": "Cancelled by user.", "history": history}
                pump_gui_events()
                result = self.execute_step(step)
                history.append({"step": step, "result": result})
                if not result.get("ok", False):
                    break
            if is_cancel_requested():
                return {"ok": False, "error": "Cancelled by user.", "history": history}
            if self.verify(goal, history):
                return {"ok": True, "steps": history}
            plan = self.replan(goal, history)

        return {"ok": False, "error": "Could not complete workflow", "history": history}

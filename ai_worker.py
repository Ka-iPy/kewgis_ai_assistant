"""AiWorker — QThread-based background worker for the AI tool-calling loop.

Runs LLM HTTP calls off the main thread so the QGIS UI stays responsive.
Tool execution is marshalled back to the main thread via Qt signals because
the QGIS API is NOT thread-safe.
"""

from __future__ import annotations

import copy
import json
import threading
from typing import Any, Optional

from qgis.PyQt.QtCore import QMutex, QThread, QWaitCondition, pyqtSignal


class AiWorker(QThread):
    """Background worker that drives the LLM ↔ tool-execution loop.

    Signals
    -------
    status_update(str)
        Current activity description for the status panel.
    append_log(str, str)
        (who, text) — ask the UI to append a chat log entry.
    request_tool(str, str, str)
        (call_id, tool_name, args_json) — ask the main thread to execute a tool.
        The main thread MUST call ``deliver_tool_result()`` when done.
    finished_ok(list)
        Emitted on success with the final internal messages list.
    finished_error(str)
        Emitted on failure with an error description.
    """

    status_update = pyqtSignal(str)
    append_log = pyqtSignal(str, str)
    request_tool = pyqtSignal(str, str, str)  # call_id, tool_name, args_json
    finished_ok = pyqtSignal(list)
    finished_error = pyqtSignal(str)

    def __init__(
        self,
        url: str,
        api_key: str,
        model: str,
        provider: str,
        messages: list[dict[str, Any]],
        active_tools: list[dict[str, Any]],
        internal_messages: list[dict[str, Any]],
        max_rounds: int = 1000,
        max_tool_payload: int = 2000,
        parent=None,
    ):
        super().__init__(parent)
        self._url = url
        self._api_key = api_key
        self._model = model
        self._provider = provider
        self._messages = messages           # the API messages list
        self._active_tools = active_tools
        self._internal_messages = internal_messages  # dock's _messages list (copy)
        self._max_rounds = max_rounds
        self._max_tool_payload = max_tool_payload

        # -- Thread synchronisation for tool execution --------------------
        self._tool_mutex = QMutex()
        self._tool_cond = QWaitCondition()
        self._tool_result: Optional[str] = None   # set by main thread

        # -- Cancel flag --------------------------------------------------
        self._cancel_lock = threading.Lock()
        self._cancelled = False

    # ------------------------------------------------------------------
    # Public API (called from main thread)
    # ------------------------------------------------------------------

    def cancel(self):
        """Request cancellation — checked between rounds."""
        with self._cancel_lock:
            self._cancelled = True

    def is_cancel_requested(self) -> bool:
        """Thread-safe cancel flag for main-thread tools (processing, subprocess waits)."""
        with self._cancel_lock:
            return self._cancelled

    def deliver_tool_result(self, result_json: str):
        """Called from the main thread after executing a tool.

        Wakes the worker thread so it can continue the loop.
        """
        self._tool_mutex.lock()
        self._tool_result = result_json
        self._tool_cond.wakeAll()
        self._tool_mutex.unlock()

    # ------------------------------------------------------------------
    # Worker thread entry point
    # ------------------------------------------------------------------

    def run(self):
        """Main loop — runs entirely in the background thread."""
        from .ai_client import AiClientError, chat_completion

        try:
            for _round in range(self._max_rounds):
                # --- Check cancellation --------------------------------
                with self._cancel_lock:
                    if self._cancelled:
                        self.finished_error.emit("Cancelled by user.")
                        return

                # --- LLM call (blocking HTTP, but we're off-main) ------
                self.status_update.emit("Thinking…")
                try:
                    result = chat_completion(
                        self._url,
                        self._api_key,
                        self._model,
                        self._messages,
                        tools=self._active_tools,
                        provider=self._provider,
                    )
                except AiClientError as e:
                    self.finished_error.emit(str(e))
                    return

                # --- Append assistant message --------------------------
                self._messages.append(result.assistant_message)
                self._internal_messages.append(
                    copy.deepcopy(result.assistant_message)
                )

                assistant_text = result.assistant_message.get("content")
                has_text = isinstance(assistant_text, str) and assistant_text.strip()

                if has_text:
                    self.append_log.emit("Assistant", assistant_text.strip())

                # --- No tool calls → we're done -----------------------
                if not result.tool_calls:
                    if not has_text:
                        c = result.assistant_message.get("content")
                        tail = c.strip() if isinstance(c, str) else ""
                        self.append_log.emit("Assistant", tail or "(no text)")
                    break

                if not has_text:
                    self.append_log.emit("Assistant", "(calling tools…)")

                # --- Execute each tool call ----------------------------
                for tc in result.tool_calls:
                    with self._cancel_lock:
                        if self._cancelled:
                            self.finished_error.emit("Cancelled by user.")
                            return

                    if not tc.name:
                        body = json.dumps(
                            {"ok": False, "error": "missing tool name"}
                        )
                    else:
                        try:
                            args = (
                                json.loads(tc.arguments_json)
                                if tc.arguments_json
                                else {}
                            )
                            if not isinstance(args, dict):
                                args = {}
                        except json.JSONDecodeError:
                            body = json.dumps(
                                {"ok": False, "error": "invalid JSON in tool arguments"}
                            )
                        else:
                            # Marshal tool execution to main thread
                            self.status_update.emit(f"Running: {tc.name}")
                            self.request_tool.emit(
                                tc.id, tc.name, json.dumps(args, ensure_ascii=False)
                            )

                            # Wait for main thread to deliver the result
                            self._tool_mutex.lock()
                            self._tool_result = None
                            while self._tool_result is None:
                                with self._cancel_lock:
                                    if self._cancelled:
                                        body = json.dumps(
                                            {"ok": False, "error": "Cancelled by user."}
                                        )
                                        self._tool_mutex.unlock()
                                        self.finished_error.emit("Cancelled by user.")
                                        return
                                self._tool_cond.wait(self._tool_mutex, 200)
                            if self._tool_result is not None:
                                body = self._tool_result
                            self._tool_mutex.unlock()

                    # Log tool result
                    preview = body if len(body) <= 1200 else body[:1200] + "…"
                    self.append_log.emit("Tool", f"{tc.name}\n{preview}")

                    # Append to messages
                    safe_body = (
                        body
                        if len(body) <= self._max_tool_payload
                        else body[: self._max_tool_payload] + "..."
                    )
                    tool_msg = {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": safe_body,
                    }
                    self._messages.append(tool_msg)
                    self._internal_messages.append(copy.deepcopy(tool_msg))

                self.status_update.emit("Thinking…")
            else:
                self.finished_error.emit(
                    f"Stopped: too many tool rounds ({self._max_rounds})."
                )
                return

            # Success
            self.finished_ok.emit(self._internal_messages)

        except Exception as e:
            self.finished_error.emit(f"Worker error: {e}")

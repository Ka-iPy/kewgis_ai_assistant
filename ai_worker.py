"""Drive model requests off the GUI thread, synchronizing QGIS calls by ID."""

from __future__ import annotations

import copy
import json
import threading
from concurrent.futures import ThreadPoolExecutor, wait

from qgis.PyQt.QtCore import QThread, pyqtSignal, pyqtSlot

from .tool_results import PAGE_TOOL, ResultPages

# A dock can disappear before a request returns. Retain its QThread until finished.
_RUNNING = set()
_HTTP = ThreadPoolExecutor(max_workers=3, thread_name_prefix="gaia-chat")


class AiWorker(QThread):
    status_update = pyqtSignal(str)
    append_log = pyqtSignal(str, str)
    request_tool = pyqtSignal(str, str, str)
    finished_ok = pyqtSignal(list)
    finished_error = pyqtSignal(str)

    def __init__(
        self,
        url,
        api_key,
        model,
        provider,
        messages,
        active_tools,
        internal_messages,
        max_rounds=50,
        max_tool_payload=2000,
        parent=None,
    ):
        super().__init__(parent)
        self._config = (url, api_key, model)
        self._provider = provider
        self._messages = messages
        self._active_tools = [*active_tools, PAGE_TOOL]
        self._names = {tool["function"]["name"] for tool in self._active_tools}
        self._internal_messages = internal_messages
        self._max_rounds = max_rounds
        self._pages = ResultPages(max_tool_payload)
        self._condition = threading.Condition()
        self._cancelled = threading.Event()
        self._pending = None
        self._tool_result = None
        self.finished.connect(self._release)

    def start(self):
        _RUNNING.add(self)
        super().start()

    @pyqtSlot()
    def _release(self):
        _RUNNING.discard(self)

    def cancel(self):
        with self._condition:
            self._cancelled.set()
            self._condition.notify_all()

    def is_cancel_requested(self):
        return self._cancelled.is_set()

    def _check(self):
        if self._cancelled.is_set():
            raise InterruptedError("Cancelled by user.")

    def deliver_tool_result(self, call_id, result_json):
        with self._condition:
            if self._pending != call_id or self._tool_result is not None or self.is_cancel_requested():
                return False
            self._tool_result = result_json
            self._condition.notify_all()
            return True

    def _tool(self, tc):
        self._check()
        if not tc.id or tc.name not in self._names:
            return json.dumps({"ok": False, "error": "Missing call ID or unavailable tool"})
        try:
            args = json.loads(tc.arguments_json or "{}")
            if not isinstance(args, dict):
                raise ValueError()
        except (ValueError, TypeError):
            return json.dumps({"ok": False, "error": "Expected a JSON object for tool arguments"})
        if tc.name == "gaia_result_page":
            return self._pages.read(str(args.get("result_id")), args.get("offset"))
        self.status_update.emit(f"Running: {tc.name}")
        with self._condition:
            self._pending = tc.id
            self._tool_result = None
        self.request_tool.emit(tc.id, tc.name, json.dumps(args, ensure_ascii=False))
        with self._condition:
            self._condition.wait_for(
                lambda: self._tool_result is not None or self.is_cancel_requested()
            )
            self._pending = None
            self._check()
            return self._pages.encode(self._tool_result)

    def _completion(self):
        from .ai_client import chat_completion

        # HTTP may take longer than the UI lifetime. A canceled call has no Qt callbacks.
        future = _HTTP.submit(
            chat_completion,
            *self._config,
            self._messages,
            tools=self._active_tools,
            provider=self._provider,
        )
        while not future.done():
            if self.is_cancel_requested():
                future.cancel()
                self._check()
            wait([future], timeout=0.1)
        self._check()
        return future.result()

    def _remember(self, message):
        self._messages.append(message)
        self._internal_messages.append(copy.deepcopy(message))

    def run(self):
        try:
            for _ in range(self._max_rounds):
                self._check()
                self.status_update.emit("Thinking…")
                result = self._completion()
                self._check()
                self._remember(result.assistant_message)
                content = result.assistant_message.get("content")
                text = content.strip() if isinstance(content, str) else ""
                if text:
                    self.append_log.emit("Assistant", text)
                if not result.tool_calls:
                    self._check()
                    if not text:
                        self.append_log.emit("Assistant", "(no text)")
                    self.finished_ok.emit(self._internal_messages)
                    return
                for call in result.tool_calls:
                    body = self._tool(call)
                    self._check()
                    self.append_log.emit("Tool", f"{call.name}\n{body}")
                    self._remember({"role": "tool", "tool_call_id": call.id, "content": body})
            self.finished_error.emit(f"Stopped after {self._max_rounds} tool rounds.")
        except Exception as exc:
            self.finished_error.emit(str(exc))

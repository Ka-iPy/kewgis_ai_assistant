import html
import json
import os
import re
from datetime import datetime

from qgis.core import QgsSettings
from qgis.gui import QgsDockWidget
from qgis.PyQt.QtCore import QEvent, Qt, QTimer, pyqtSlot
from qgis.PyQt.QtGui import QFont
from qgis.PyQt.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .ai_worker import AiWorker
from .context_builder import build_project_context
from .settings_dialog import SETTINGS_GROUP, SettingsDialog
from .scripts_dialog import UsedScriptsDialog
from .tools import SIMPLE_MODE_TOOLS, TOOLS, execute_tool
from .tools.run_context import clear_active_worker, set_active_worker
from .tools.state import script_tracker

_MAX_TOOL_ROUNDS = 50
_MAX_CONTEXT_TURNS = 10
_MAX_TOOL_PAYLOAD = 2000
AI_DOCK_INSTANCE = None

# ---------------------------------------------------------------------------
# System prompt builders
# ---------------------------------------------------------------------------

_BASE_SYSTEM_PROMPT = """You are Gaia, a GIS assistant in QGIS. Work from the active tool schemas.
Use the simplest available tool that fits the request. Inspect actual layer names, IDs,
field names and CRSs first. Use layer IDs for ambiguous names. Explain results, units
and any remaining limitations briefly. Check ok and output IDs before claiming success.
A failed or canceled request may have completed earlier actions. Never replay those edits.
Ask before replacing existing data when the user's request is ambiguous.
Coordinates and geometry expressions use layer CRS units. Transform to EPSG:4326 before
calling X longitude or Y latitude. Distance, buffer and density tools use metres and a
projected measurement CRS. For geographic layers prefer ellipsoidal geometry calculations.
Use selection or a rule-based style when only part of a layer should change.
An oversized response has result_id, chunk and next_offset. Use gaia_result_page with
that ID and offset for missing information. Join chunks in order to reconstruct JSON.
Only call tools listed in this request. Never invent a missing result or a tool name."""

_ADVANCED_ADDENDUM = """Use ArcGeek parameter discovery before running an unfamiliar algorithm.
Use the interactive dialog if the user wants to check settings first. Confirm model inputs,
target prompt, weights and spectral bands before inference. Report missing setup as such.
Prefer dedicated tools over scripts. Use scripts only when necessary or explicitly requested.
Inspect the actual UI before interacting with widgets. Avoid repeating completed actions."""


def _build_system_prompt(
    include_context: bool, simple_mode: bool, include_samples: bool
) -> str:
    parts = [_BASE_SYSTEM_PROMPT]

    if not simple_mode:
        parts.append(_ADVANCED_ADDENDUM)

    if include_context:
        ctx = build_project_context(
            include_fields=True,
            include_samples=include_samples,
        )
        parts.append(f"\n--- Current QGIS context ---\n{ctx}\n--- End context ---")

    return "\n".join(parts)


# ---------------------------------------------------------------------------
# History sanitisation (Gemini compatibility)
# ---------------------------------------------------------------------------


def _sanitize_history(messages: list[dict]) -> list[dict]:
    """Budget by complete user turns and carry compact outcome summaries forward."""
    from .tool_results import summary
    turns = []
    for message in messages:
        role = message.get("role")
        content = message.get("content") or ""
        if role == "user":
            turns.append([{"role": "user", "content": content}, [], []])
        elif turns and role == "assistant" and isinstance(content, str) and content.strip():
            turns[-1][1].append(content)
        elif turns and role == "tool":
            try:
                outcome = summary(json.loads(content))
            except (ValueError, TypeError, AttributeError):
                continue
            if outcome.keys() - {"ok"} and outcome not in turns[-1][2]:
                turns[-1][2].append(outcome)
    clean = []
    for user, texts, results in turns[-_MAX_CONTEXT_TURNS:]:
        clean.append(user)
        if results:
            texts.append("Tool outcomes " + json.dumps(results, ensure_ascii=False))
        if texts:
            clean.append({"role": "assistant", "content": "\n".join(texts)})
    return clean


# ---------------------------------------------------------------------------
# Dock widget
# ---------------------------------------------------------------------------


class AiAssistantDock(QgsDockWidget):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("GAIA-alpha"))
        self.setObjectName("GaiaAlphaDock")

        self.iface = iface
        self._messages: list[dict] = []
        self._log_blocks: list[str] = []
        self._worker: AiWorker | None = None
        self._discard = False
        self._in_tool = False
        self._done_pending = False
        self._closing = False
        self._completed = []
        global AI_DOCK_INSTANCE
        AI_DOCK_INSTANCE = self

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(4, 4, 4, 4)

        self.log = QTextBrowser()
        self.log.setOpenExternalLinks(True)
        mono = QFont("monospace")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        self.log.setFont(mono)

        self.input = QPlainTextEdit()
        self.input.setPlaceholderText(
            self.tr("Ask about your map, data, or GIS workflow…")
        )
        self.input.setFixedHeight(72)
        self.input.installEventFilter(self)

        # --- Button row ---------------------------------------------------
        row = QHBoxLayout()
        self.send_btn = QPushButton(self.tr("Send"))
        self.send_btn.setDefault(True)
        self.send_btn.clicked.connect(self._on_send)
        self.clear_btn = QPushButton(self.tr("Clear chat"))
        self.clear_btn.clicked.connect(self._clear_chat)
        self.save_btn = QPushButton(self.tr("Save Chat"))
        self.save_btn.setToolTip(self.tr("Export conversation to a Markdown file"))
        self.save_btn.clicked.connect(self._save_chat)
        self.save_btn.setEnabled(False)
        self.load_btn = QPushButton(self.tr("Load Chat"))
        self.load_btn.setToolTip(self.tr("Import conversation from a Markdown file"))
        self.load_btn.clicked.connect(self._load_chat)
        self.scripts_btn = QPushButton(self.tr("View Used Scripts"))
        self.scripts_btn.clicked.connect(self._view_used_scripts)
        self.settings_btn = QPushButton(self.tr("Settings…"))
        self.settings_btn.clicked.connect(self._open_settings)
        row.addWidget(self.send_btn)
        row.addWidget(self.clear_btn)
        row.addWidget(self.save_btn)
        row.addWidget(self.load_btn)
        row.addWidget(self.scripts_btn)
        row.addStretch()
        row.addWidget(self.settings_btn)

        # --- Status bar (hidden by default) --------------------------------
        self._status_bar = QWidget()
        status_layout = QHBoxLayout(self._status_bar)
        status_layout.setContentsMargins(4, 2, 4, 2)

        self._status_icon = QLabel("🤖")
        self._status_label = QLabel("")
        self._status_label.setStyleSheet(
            "color: #1565c0; font-weight: bold; font-size: 12px;"
        )
        self._cancel_btn = QPushButton(self.tr("Cancel"))
        self._cancel_btn.setFixedWidth(70)
        self._cancel_btn.setStyleSheet(
            "background-color: #c62828; color: white; border-radius: 3px; padding: 2px 8px;"
        )
        self._cancel_btn.clicked.connect(self._on_cancel)

        status_layout.addWidget(self._status_icon)
        status_layout.addWidget(self._status_label, stretch=1)
        status_layout.addWidget(self._cancel_btn)

        self._status_bar.setStyleSheet(
            "background-color: #e3f2fd; border: 1px solid #90caf9; border-radius: 4px;"
        )
        self._status_bar.hide()

        # --- Assemble layout -----------------------------------------------
        layout.addWidget(QLabel(self.tr("Conversation")))
        layout.addWidget(self.log, stretch=1)
        layout.addWidget(self._status_bar)
        layout.addWidget(self.input)
        layout.addLayout(row)

        self.setWidget(body)

        # --- Typing animation timer (kept for backwards compat) -----------
        self._typing_timer = QTimer(self)
        self._typing_timer.setInterval(400)
        self._typing_timer.timeout.connect(self._animate_status)
        self._status_phase = 0

    def eventFilter(self, obj, event):
        event_types = (
            getattr(QEvent, "KeyPress", None),
            getattr(QEvent.Type, "KeyPress", None) if hasattr(QEvent, "Type") else None,
        )
        if obj == self.input and event.type() in [
            t for t in event_types if t is not None
        ]:
            key = event.key()
            return_keys = (
                getattr(Qt, "Key_Return", None),
                getattr(Qt, "Key_Enter", None),
                getattr(Qt.Key, "Key_Return", None) if hasattr(Qt, "Key") else None,
                getattr(Qt.Key, "Key_Enter", None) if hasattr(Qt, "Key") else None,
            )
            is_return = key in [k for k in return_keys if k is not None]

            shift_mod = getattr(Qt, "ShiftModifier", None)
            if shift_mod is None and hasattr(Qt, "KeyboardModifier"):
                shift_mod = getattr(Qt.KeyboardModifier, "ShiftModifier", None)

            has_shift = bool(event.modifiers() & shift_mod) if shift_mod else False

            if is_return and not has_shift:
                self._on_send()
                return True
        return super().eventFilter(obj, event)

    # ------------------------------------------------------------------
    # Settings helpers
    # ------------------------------------------------------------------

    def _settings(self) -> QgsSettings:
        return QgsSettings()

    def _read_config(self) -> tuple[str, str, str, str, bool, bool, bool]:
        """Returns (url, key, model, provider, include_ctx, simple_mode, include_samples)."""
        s = self._settings()
        s.beginGroup(SETTINGS_GROUP)
        url = s.value("api_endpoint", "https://api.openai.com/v1/chat/completions", str)
        key = s.value("api_key", "", str)
        model = s.value("model", "gpt-4o-mini", str)
        provider = s.value("provider", "OpenAI", str)
        ctx = s.value("include_context", True, type=bool)
        simple = s.value("simple_mode", False, type=bool)
        samples = s.value("include_samples", False, type=bool)
        s.endGroup()
        return url, key, model, provider, ctx, simple, samples

    # ------------------------------------------------------------------
    # UI helpers
    # ------------------------------------------------------------------

    def _append_log(self, who: str, text: str):
        color = "#1565c0" if who == "You" else "#2e7d32"
        if who == "Tool":
            color = "#6a1b9a"
        if who == "Error":
            color = "#c62828"

        header = f'<b style="color:{color}">{html.escape(who)}</b>'
        if who == "Assistant":
            from .markdown_renderer import markdown_to_html

            body = markdown_to_html(text)
        else:
            body = f"<pre style='white-space:pre-wrap'>{html.escape(text)}</pre>"

        # Accumulate isolated HTML blocks and re-render the full document
        # each time.  This avoids QTextBrowser.append() carrying over open
        # block-level context (e.g. <ul>) from a previous message.
        self._log_blocks.append(f"<div>{header}{body}</div><hr/>")
        self.log.setHtml("".join(self._log_blocks))
        # Scroll to bottom
        sb = self.log.verticalScrollBar()
        sb.setValue(sb.maximum())

    # --- Status bar helpers -----------------------------------------------

    _STATUS_FRAMES = ["●○○", "●●○", "●●●", "○●●", "○○●", "○○○"]

    def _show_status(self, text: str):
        """Show the status bar with the given activity text."""
        self._status_label.setText(text)
        self._status_phase = 0
        self._status_bar.show()
        self._typing_timer.start()

    def _update_status_text(self, text: str):
        """Update just the status text (called from worker signal)."""
        self._status_label.setText(text)

    def _animate_status(self):
        """Cycle the animation in the status icon."""
        self._status_phase = (self._status_phase + 1) % len(self._STATUS_FRAMES)
        dots = self._STATUS_FRAMES[self._status_phase]
        self._status_icon.setText(f"🤖 {dots}")

    def _hide_status(self):
        """Hide the status bar."""
        self._typing_timer.stop()
        self._status_bar.hide()
        self._status_icon.setText("🤖")

    def _clear_chat(self):
        self._typing_timer.stop()
        if self._worker:
            self._discard = True
            self._worker.cancel()
        self._completed.clear()
        self._messages.clear()
        self._log_blocks.clear()
        self.log.clear()
        self._hide_status()
        self.save_btn.setEnabled(False)

    def shutdown(self):
        global AI_DOCK_INSTANCE
        self._closing = True
        if self._worker:
            self._discard = True
            self._worker.cancel()
            if not self._in_tool:
                clear_active_worker(self._worker)
        if AI_DOCK_INSTANCE is self:
            AI_DOCK_INSTANCE = None

    def _open_settings(self):
        dlg = SettingsDialog(self)
        dlg.exec()

    def _view_used_scripts(self):
        scripts = script_tracker.get_scripts()
        if not scripts:
            QMessageBox.information(
                self,
                self.tr("View Used Scripts"),
                self.tr("No scripts have been executed in this session yet."),
            )
            return
            
        dlg = UsedScriptsDialog(scripts, self)
        dlg.exec()

    def _save_chat(self):
        """Export the current conversation to a Markdown file."""
        if not self._messages:
            return

        # Build Markdown content
        ts = datetime.now().strftime("%Y-%m-%d %H:%M")
        lines = [f"# GAIA-alpha Chat — {ts}\n"]
        for msg in self._messages:
            role = msg.get("role", "")
            content = msg.get("content", "")
            if role == "user":
                lines.append(f"## 🧑 You\n\n{content}\n\n---\n")
            elif role == "assistant" and content:
                lines.append(f"## 🤖 Assistant\n\n{content}\n\n---\n")
            # tool / system messages are internal — skip

        md_text = "\n".join(lines)

        default_name = f"gaia_chat_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"
        path, _ = QFileDialog.getSaveFileName(
            self,
            self.tr("Save Chat History"),
            os.path.join(os.path.expanduser("~"), default_name),
            self.tr("Markdown Files (*.md);;All Files (*)"),
        )
        if not path:
            return  # user cancelled

        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(md_text)
            QMessageBox.information(
                self,
                self.tr("Save Chat"),
                self.tr(f"Chat saved to:\n{path}"),
            )
        except OSError as exc:
            QMessageBox.warning(
                self,
                self.tr("Save Chat"),
                self.tr(f"Failed to save:\n{exc}"),
            )

    def _load_chat(self):
        """Import a previously saved Markdown chat file."""
        # Don't allow loading while worker is running
        if self._worker:
            return

        path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Load Chat History"),
            os.path.expanduser("~"),
            self.tr("Markdown Files (*.md);;All Files (*)"),
        )
        if not path:
            return  # user cancelled

        # Warn if there is an existing conversation
        if self._messages:
            reply = QMessageBox.question(
                self,
                self.tr("Load Chat"),
                self.tr(
                    "Loading a file will replace the current conversation.\n"
                    "Continue?"
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        try:
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()
        except OSError as exc:
            QMessageBox.warning(
                self,
                self.tr("Load Chat"),
                self.tr(f"Failed to read file:\n{exc}"),
            )
            return

        # Parse the Markdown sections back into messages
        # Split on ## headings that match our save format
        section_pattern = re.compile(
            r"^## (?:🧑 You|🤖 Assistant)\s*$", re.MULTILINE
        )
        parts = section_pattern.split(content)
        headers = section_pattern.findall(content)

        messages: list[dict] = []
        for header, body in zip(headers, parts[1:]):
            # Strip the trailing --- separator and whitespace
            body = body.strip().removesuffix("---").strip()
            if not body:
                continue
            if "You" in header:
                messages.append({"role": "user", "content": body})
            elif "Assistant" in header:
                messages.append({"role": "assistant", "content": body})

        if not messages:
            QMessageBox.information(
                self,
                self.tr("Load Chat"),
                self.tr("No conversation found in the file."),
            )
            return

        # Replace current state
        self._messages = messages
        self._log_blocks.clear()
        self.log.clear()
        for msg in self._messages:
            role = msg["role"]
            who = "You" if role == "user" else "Assistant"
            self._append_log(who, msg["content"])
        self.save_btn.setEnabled(True)

    # ------------------------------------------------------------------
    # Cancel handler
    # ------------------------------------------------------------------

    def _on_cancel(self):
        """Cancel the running worker."""
        if self._worker:
            self._worker.cancel()
            self._update_status_text("Cancelling…")

    # ------------------------------------------------------------------
    # Main send handler (async — non-blocking)
    # ------------------------------------------------------------------

    def _on_send(self):
        text = self.input.toPlainText().strip()
        if not text:
            return

        # Don't allow sending while worker is running
        if self._worker:
            return

        url, api_key, model, provider, include_ctx, simple_mode, include_samples = (
            self._read_config()
        )
        if not url:
            QMessageBox.warning(
                self,
                self.tr("GAIA-alpha"),
                self.tr("Configure the API URL in Settings first."),
            )
            return

        self.input.clear()
        self._append_log("You", text)

        self._discard = False
        self._completed.clear()
        self._messages.append({"role": "user", "content": text})
        self.save_btn.setEnabled(True)

        system_prompt = _build_system_prompt(
            include_context=include_ctx,
            simple_mode=simple_mode,
            include_samples=include_samples,
        )

        api_messages: list[dict] = [{"role": "system", "content": system_prompt}]
        api_messages.extend(_sanitize_history(self._messages))

        # Choose tool set based on mode
        active_tools = SIMPLE_MODE_TOOLS if simple_mode else TOOLS

        # Disable input
        self.send_btn.setEnabled(False)
        self.input.setEnabled(False)
        self._show_status("Thinking…")

        # Create and start worker
        self._worker = AiWorker(
            url=url,
            api_key=api_key,
            model=model,
            provider=provider,
            messages=api_messages,
            active_tools=active_tools,
            internal_messages=list(self._messages),  # copy for the worker
            max_rounds=_MAX_TOOL_ROUNDS,
            max_tool_payload=_MAX_TOOL_PAYLOAD,
            parent=None,  # prevent parent-thread affinity issues
        )

        # Connect signals
        self._worker.status_update.connect(self._on_worker_status)
        self._worker.append_log.connect(self._on_worker_log)
        self._worker.request_tool.connect(self._on_worker_tool_request)
        self._worker.finished_ok.connect(self._on_worker_finished)
        self._worker.finished_error.connect(self._on_worker_error)
        self._worker.finished.connect(self._on_worker_thread_done)

        set_active_worker(self._worker)
        self._worker.start()

    # ------------------------------------------------------------------
    # Worker signal slots (main thread)
    # ------------------------------------------------------------------

    def _accept_sender(self):
        return (self._worker is not None and self.sender() is self._worker
                and not self._discard and not self._closing)

    @pyqtSlot(str)
    def _on_worker_status(self, text):
        if self._accept_sender() and not self._worker.is_cancel_requested():
            self._update_status_text(text)

    @pyqtSlot(str, str)
    def _on_worker_log(self, who, text):
        if self._accept_sender() and not self._worker.is_cancel_requested():
            self._append_log(who, text)

    @pyqtSlot(str, str, str)
    def _on_worker_tool_request(self, call_id, tool_name, args_json):
        from .tool_results import summary
        if not self._accept_sender() or self._worker.is_cancel_requested():
            return
        worker = self._worker
        self._in_tool = True
        try:
            result = execute_tool(tool_name, json.loads(args_json), self.iface)
            outcome = json.loads(result)
            if not self._discard and (outcome.get("ok") or outcome.get("completed_steps")):
                self._completed.append({"tool": tool_name, **summary(outcome)})
        except Exception as exc:
            result = json.dumps({"ok": False, "error": str(exc)})
        finally:
            self._in_tool = False
            worker.deliver_tool_result(call_id, result)
            if self._closing or self._done_pending:
                self._cleanup(worker)

    @pyqtSlot(list)
    def _on_worker_finished(self, final_messages):
        if self._accept_sender() and not self._worker.is_cancel_requested():
            self._messages = final_messages
            self.save_btn.setEnabled(bool(final_messages))

    @pyqtSlot(str)
    def _on_worker_error(self, error_msg):
        if not self._accept_sender():
            return
        if self._completed:
            error_msg += "\nEarlier tool results were retained. Review the project before retrying. "
            error_msg += json.dumps(self._completed, ensure_ascii=False)
        self._messages.append({"role": "assistant", "content": error_msg})
        self._append_log("Error", error_msg)

    @pyqtSlot()
    def _on_worker_thread_done(self):
        if self.sender() is not self._worker:
            return
        if self._in_tool:
            self._done_pending = True
        else:
            self._cleanup(self.sender())

    def _cleanup(self, worker):
        if worker is not self._worker:
            return
        clear_active_worker(worker)
        self._done_pending = False
        self._worker = None
        if not self._closing:
            self._hide_status()
            self.send_btn.setEnabled(True)
            self.input.setEnabled(True)

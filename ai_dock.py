import copy
import html
import json

from qgis.core import QgsSettings
from qgis.gui import QgsDockWidget
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QFont
from qgis.PyQt.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .ai_client import AiClientError, chat_completion
from .context_builder import build_project_context
from .qgis_tools import TOOLS, execute_tool
from .settings_dialog import SETTINGS_GROUP, SettingsDialog

_MAX_TOOL_ROUNDS = 12
_MAX_CONTEXT_MESSAGES = 6
_MAX_TOOL_PAYLOAD = 2000
AI_DOCK_INSTANCE = None


class AiAssistantDock(QgsDockWidget):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("KewGIS AI Assistant"))
        self.setObjectName("KewGISAiAssistantDock")

        self.iface = iface
        self._messages: list[dict] = []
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

        row = QHBoxLayout()
        self.send_btn = QPushButton(self.tr("Send"))
        self.send_btn.setDefault(True)
        self.send_btn.clicked.connect(self._on_send)
        self.clear_btn = QPushButton(self.tr("Clear chat"))
        self.clear_btn.clicked.connect(self._clear_chat)
        self.settings_btn = QPushButton(self.tr("Settings…"))
        self.settings_btn.clicked.connect(self._open_settings)
        row.addWidget(self.send_btn)
        row.addWidget(self.clear_btn)
        row.addStretch()
        row.addWidget(self.settings_btn)

        layout.addWidget(QLabel(self.tr("Conversation")))
        layout.addWidget(self.log, stretch=1)
        layout.addWidget(self.input)
        layout.addLayout(row)

        self.setWidget(body)

    def _settings(self) -> QgsSettings:
        return QgsSettings()

    def _read_config(self) -> tuple[str, str, str, bool]:
        s = self._settings()
        s.beginGroup(SETTINGS_GROUP)
        url = s.value("api_endpoint", "https://api.openai.com/v1/chat/completions", str)
        key = s.value("api_key", "", str)
        model = s.value("model", "gpt-4o-mini", str)
        ctx = s.value("include_context", True, type=bool)
        s.endGroup()
        return url, key, model, ctx

    def _system_prompt(self, include_context: bool) -> str:
        base = (
            "You are a highly capable GIS assistant inside QGIS. "
            "CRITICAL CAPABILITY: You have a tool called 'qgis_execute_python_code' which allows you to execute "
            "ANY arbitrary PyQGIS code. Use this tool whenever you need to interact with the map, query advanced spatial data, "
            "or automate a QGIS workflow. The 'iface' object is provided in the local scope of your script. "
            "Write the PyQGIS code, use print() to output whatever data you need, and the results will be returned to you. "
            "ALWAYS include necessary imports at the top of your script (e.g., 'from qgis.core import *', 'import processing'). "
            "NOTE: 'processing' is a top-level module, do NOT use 'qgis.core.processing'. "
            "To manage layer visibility, use the layer tree (e.g., iface.layerTreeView().layerTreeModel()). "
            "Give concise, practical answers to the user. "
            "When the user asks about their data, rely on the optional context block if present; "
            "do not invent layer names or paths. "
            "When the user asks you to draw, digitize, create geometries, or change attributes, "
            "use the qgis_* tools. Prefer qgis_create_memory_layer for new drawings unless they "
            "explicitly want edits persisted to an existing file layer. "
            "Use WKT in the map CRS (see context crs_authid). "
            "After tool calls, briefly confirm what changed in plain language. "
            "IMPORTANT: When the user asks to color, highlight, or style only certain features "
            "(e.g. 'color dense areas red', 'highlight buildings near roads'), ALWAYS use "
            "qgis_style_features_by_expression with a QGIS expression. NEVER color the entire layer "
            "unless explicitly requested. Density can be approximated using nearest neighbor distance "
            "or feature count within a buffer. "
            "--- Web Search Capability --- "
            "You have a 'web_search' tool to search the internet for current information, definitions, "
            "or anything not available in the QGIS project context. Use it when you need: "
            "- Up-to-date information or recent data "
            "- Definitions of GIS concepts or terminology "
            "- Information about GIS software, formats, or standards "
            "- General knowledge not available in the project context "
            "Be specific with search queries and include relevant keywords. "
            "--- Geometry Rules --- "
            "- Coordinates are NOT stored in attributes like osm_id or id. "
            "- Always use geometry functions to get spatial info: "
            "  * y(centroid($geometry)) returns latitude/Y coordinate "
            "  * x(centroid($geometry)) returns longitude/X coordinate "
            "- 'North' ALWAYS means higher Y values. "
            "- For 'northmost features', use: y(centroid($geometry)) > max_y - tolerance "
            "- Never guess spatial info from attribute fields. "
            "--- Common Expressions --- "
            "- Northmost buildings: y(centroid($geometry)) > aggregate('layer','max', y(centroid($geometry))) - 0.0005 "
            "- Selected features: $id IN (get_feature_ids from selection) "
            "- Nearest distance: minimum distance to features in another layer"
        )
        if include_context:
            ctx = build_project_context()
            return f"{base}\n\n--- Current QGIS context ---\n{ctx}\n--- End context ---"
        return base

    def _append_log(self, who: str, text: str):
        safe = html.escape(text)
        color = "#1565c0" if who == "user" else "#2e7d32"
        if who == "Tool":
            color = "#6a1b9a"
        if who == "Error":
            color = "#c62828"
        self.log.append(f'<p><b style="color:{color}">{html.escape(who)}</b></p>')
        self.log.append(f"<pre style='white-space:pre-wrap'>{safe}</pre><hr/>")

    def _clear_chat(self):
        self._messages.clear()
        self.log.clear()

    def _open_settings(self):
        dlg = SettingsDialog(self)
        dlg.exec()

    def _on_send(self):
        text = self.input.toPlainText().strip()
        if not text:
            return

        url, api_key, model, include_ctx = self._read_config()
        if not url:
            QMessageBox.warning(
                self,
                self.tr("KewGIS AI Assistant"),
                self.tr("Configure the API URL in Settings first."),
            )
            return

        self.input.clear()
        self._append_log("You", text)

        undo_idx = len(self._messages)
        self._messages.append({"role": "user", "content": text})

        messages: list[dict] = [
            {"role": "system", "content": self._system_prompt(include_ctx)}
        ]
        messages.extend(copy.deepcopy(self._messages[-_MAX_CONTEXT_MESSAGES:]))

        self.send_btn.setEnabled(False)
        try:
            for _round in range(_MAX_TOOL_ROUNDS):
                result = chat_completion(url, api_key, model, messages, tools=TOOLS)

                messages.append(result.assistant_message)
                self._messages.append(copy.deepcopy(result.assistant_message))

                assistant_preview = result.assistant_message.get("content")
                if isinstance(assistant_preview, str) and assistant_preview.strip():
                    self._append_log("Assistant", assistant_preview.strip())

                if not result.tool_calls:
                    if not (
                        isinstance(assistant_preview, str) and assistant_preview.strip()
                    ):
                        c = result.assistant_message.get("content")
                        tail = c.strip() if isinstance(c, str) else ""
                        self._append_log("Assistant", tail or self.tr("(no text)"))
                    break

                if (
                    not isinstance(assistant_preview, str)
                    or not assistant_preview.strip()
                ):
                    self._append_log("Assistant", self.tr("(calling tools…)"))

                for tc in result.tool_calls:
                    if not tc.name:
                        body = json.dumps({"ok": False, "error": "missing tool name"})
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
                            body = execute_tool(tc.name, args, self.iface)

                    preview = body if len(body) <= 1200 else body[:1200] + "…"
                    self._append_log("Tool", f"{tc.name}\n{preview}")

                    safe_body = (
                        body
                        if len(body) <= _MAX_TOOL_PAYLOAD
                        else body[:_MAX_TOOL_PAYLOAD] + "..."
                    )
                    tool_msg = {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": safe_body,
                    }
                    messages.append(tool_msg)
                    self._messages.append(copy.deepcopy(tool_msg))
            else:
                raise AiClientError(
                    self.tr("Stopped: too many tool rounds ({0}).").format(
                        _MAX_TOOL_ROUNDS
                    )
                )

        except AiClientError as e:
            self._messages = self._messages[:undo_idx]
            self._append_log("Error", str(e))
        finally:
            self.send_btn.setEnabled(True)

import html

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
from .settings_dialog import SETTINGS_GROUP, SettingsDialog


class AiAssistantDock(QgsDockWidget):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("KewGIS AI Assistant"))
        self.setObjectName("KewGISAiAssistantDock")

        self.iface = iface
        self._messages: list[dict[str, str]] = []

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(4, 4, 4, 4)

        self.log = QTextBrowser()
        self.log.setOpenExternalLinks(True)
        mono = QFont("monospace")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        self.log.setFont(mono)

        self.input = QPlainTextEdit()
        self.input.setPlaceholderText(self.tr("Ask about your map, data, or GIS workflow…"))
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
            "You are a helpful GIS assistant inside QGIS. "
            "Give concise, practical answers. "
            "When the user asks about their data, rely on the optional context block if present; "
            "do not invent layer names or paths."
        )
        if include_context:
            ctx = build_project_context()
            return f"{base}\n\n--- Current QGIS context ---\n{ctx}\n--- End context ---"
        return base

    def _append_log(self, who: str, text: str):
        safe = html.escape(text)
        color = "#1565c0" if who == "user" else "#2e7d32"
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
        self._messages.append({"role": "user", "content": text})

        messages = [{"role": "system", "content": self._system_prompt(include_ctx)}]
        messages.extend(self._messages)

        self.send_btn.setEnabled(False)
        try:
            reply = chat_completion(url, api_key, model, messages)
        except AiClientError as e:
            self._append_log("Error", str(e))
            self._messages.pop()
        else:
            self._append_log("Assistant", reply)
            self._messages.append({"role": "assistant", "content": reply})
        finally:
            self.send_btn.setEnabled(True)

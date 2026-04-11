from qgis.core import QgsSettings
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
)

SETTINGS_GROUP = "kewgis_ai_assistant"


class SettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("KewGIS AI Assistant — Settings"))
        self._settings = QgsSettings()

        self.endpoint_edit = QLineEdit()
        self.endpoint_edit.setPlaceholderText("https://api.openai.com/v1/chat/completions")

        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText(self.tr("API key (optional for some local servers)"))

        self.model_edit = QLineEdit()
        self.model_edit.setPlaceholderText("gpt-4o-mini")

        self.context_check = QCheckBox(self.tr("Include project / active layer context in requests"))
        self.context_check.setToolTip(
            self.tr("Sends project title, map CRS, and active layer summary with each message.")
        )

        form = QFormLayout()
        form.addRow(self.tr("Chat completions URL:"), self.endpoint_edit)
        form.addRow(self.tr("API key:"), self.key_edit)
        form.addRow(self.tr("Model:"), self.model_edit)
        form.addRow(self.context_check)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

        self._load()

    def _load(self):
        self._settings.beginGroup(SETTINGS_GROUP)
        self.endpoint_edit.setText(
            self._settings.value(
                "api_endpoint",
                "https://api.openai.com/v1/chat/completions",
                str,
            )
        )
        self.key_edit.setText(self._settings.value("api_key", "", str))
        self.model_edit.setText(self._settings.value("model", "gpt-4o-mini", str))
        self.context_check.setChecked(
            self._settings.value("include_context", True, type=bool)
        )
        self._settings.endGroup()

    def _on_accept(self):
        url = self.endpoint_edit.text().strip()
        if not url:
            QMessageBox.warning(self, self.tr("Settings"), self.tr("Please enter an API URL."))
            return
        self._settings.beginGroup(SETTINGS_GROUP)
        self._settings.setValue("api_endpoint", url)
        self._settings.setValue("api_key", self.key_edit.text())
        self._settings.setValue("model", self.model_edit.text().strip() or "gpt-4o-mini")
        self._settings.setValue("include_context", self.context_check.isChecked())
        self._settings.endGroup()
        self.accept()

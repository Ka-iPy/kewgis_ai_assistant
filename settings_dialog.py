from qgis.core import QgsSettings
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

SETTINGS_GROUP = "gaia_alpha"

# Provider presets: (endpoint_url, default_model)
_PROVIDERS = {
    "OpenAI": (
        "https://api.openai.com/v1/chat/completions",
        "gpt-4o-mini",
    ),
    "Gemini": (
        "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "gemini-2.0-flash",
    ),
    "Claude": (
        "https://api.anthropic.com/v1/messages",
        "claude-sonnet-4-20250514",
    ),
    "Custom": ("", ""),
}


class SettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("GAIA-alpha — Settings"))
        self._settings = QgsSettings()

        # --- Provider selector ---
        self.provider_combo = QComboBox()
        self.provider_combo.addItems(list(_PROVIDERS.keys()))
        self.provider_combo.currentTextChanged.connect(self._on_provider_changed)

        # --- API settings ---
        self.endpoint_edit = QLineEdit()
        self.endpoint_edit.setPlaceholderText("https://api.openai.com/v1/chat/completions")

        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText(self.tr("API key (optional for some local servers)"))

        self.model_edit = QLineEdit()
        self.model_edit.setPlaceholderText("gpt-4o-mini")

        api_form = QFormLayout()
        api_form.addRow(self.tr("Provider:"), self.provider_combo)
        api_form.addRow(self.tr("Chat completions URL:"), self.endpoint_edit)
        api_form.addRow(self.tr("API key:"), self.key_edit)
        api_form.addRow(self.tr("Model:"), self.model_edit)

        api_group = QGroupBox(self.tr("API Connection"))
        api_group.setLayout(api_form)

        # --- Context settings ---
        self.context_check = QCheckBox(self.tr("Include project / layer context in requests"))
        self.context_check.setToolTip(
            self.tr(
                "Sends project title, map CRS, and layer summaries (including field names) "
                "with each message. Recommended."
            )
        )
        self.context_check.setChecked(True)

        self.samples_check = QCheckBox(self.tr("Include sample data rows for active layer"))
        self.samples_check.setToolTip(
            self.tr(
                "Sends the first 3 data rows of the active layer so the model can build "
                "correct attribute expressions. Uses more tokens."
            )
        )

        context_form = QFormLayout()
        context_form.addRow(self.context_check)
        context_form.addRow(self.samples_check)

        context_group = QGroupBox(self.tr("Context"))
        context_group.setLayout(context_form)

        # --- Model capability settings ---
        self.simple_mode_check = QCheckBox(
            self.tr("Simple mode (recommended for weaker/local models)")
        )
        self.simple_mode_check.setToolTip(
            self.tr(
                "Hides the 'execute Python code' and 'plan and execute' tools from the model. "
                "The model will use only structured declarative tools (styling, querying, "
                "layer operations), which weaker models handle more reliably.\n\n"
                "Disable this for capable models (GPT-4o, Claude 3.5+, Gemini 2.0) that can "
                "write correct PyQGIS code."
            )
        )

        hint_label = QLabel(
            self.tr(
                "<i>Simple mode is best for small/local models (Mistral-7B, Llama-3 8B, etc.). "
                "Disable for frontier models that can reliably write Python.</i>"
            )
        )
        hint_label.setWordWrap(True)

        capability_form = QFormLayout()
        capability_form.addRow(self.simple_mode_check)
        capability_form.addRow(hint_label)

        capability_group = QGroupBox(self.tr("Model Capability"))
        capability_group.setLayout(capability_form)

        # --- External API keys ---
        self.sh_client_id_edit = QLineEdit()
        self.sh_client_id_edit.setPlaceholderText(self.tr("Sentinel Hub OAuth2 Client ID"))
        self.sh_client_secret_edit = QLineEdit()
        self.sh_client_secret_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.sh_client_secret_edit.setPlaceholderText(self.tr("Sentinel Hub OAuth2 Client Secret"))
        self.opentopo_key_edit = QLineEdit()
        self.opentopo_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.opentopo_key_edit.setPlaceholderText(self.tr("portal.opentopography.org → API Key"))
        self.cds_key_edit = QLineEdit()
        self.cds_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.cds_key_edit.setPlaceholderText(self.tr("cds.climate.copernicus.eu → Personal Access Token"))
        self.noaa_token_edit = QLineEdit()
        self.noaa_token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.noaa_token_edit.setPlaceholderText(self.tr("ncdc.noaa.gov/cdo-web/token"))
        self.maptiler_key_edit = QLineEdit()
        self.maptiler_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.maptiler_key_edit.setPlaceholderText(self.tr("cloud.maptiler.com → API Key"))
        self.pc_key_edit = QLineEdit()
        self.pc_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.pc_key_edit.setPlaceholderText(self.tr("planetarycomputer.microsoft.com → API Key (optional)"))

        ext_form = QFormLayout()
        ext_form.addRow(self.tr("Sentinel Hub Client ID:"), self.sh_client_id_edit)
        ext_form.addRow(self.tr("Sentinel Hub Client Secret:"), self.sh_client_secret_edit)
        ext_form.addRow(self.tr("OpenTopography API Key:"), self.opentopo_key_edit)
        ext_form.addRow(self.tr("Copernicus CDS Token:"), self.cds_key_edit)
        ext_form.addRow(self.tr("NOAA CDO Token:"), self.noaa_token_edit)
        ext_form.addRow(self.tr("MapTiler API Key:"), self.maptiler_key_edit)
        ext_form.addRow(self.tr("Planetary Computer Key:"), self.pc_key_edit)

        ext_hint = QLabel(self.tr(
            "<i>Open-Meteo, NASA Earthdata search, IRI Data Library, and OSM tiles "
            "work without any API key.</i>"
        ))
        ext_hint.setWordWrap(True)
        ext_form.addRow(ext_hint)

        ext_group = QGroupBox(self.tr("External API Keys"))
        ext_group.setLayout(ext_form)

        # --- GeoAI Plugin ---
        self._geoai_status_label = QLabel()
        self._geoai_status_label.setWordWrap(True)
        self._update_geoai_status()

        self._geoai_install_btn = QPushButton(self.tr("Open Plugin Manager…"))
        self._geoai_install_btn.setToolTip(
            self.tr("Opens the QGIS Plugin Manager so you can search for and install 'GeoAI'.")
        )
        self._geoai_install_btn.clicked.connect(self._open_plugin_manager)

        self._geoai_refresh_btn = QPushButton(self.tr("Refresh Status"))
        self._geoai_refresh_btn.clicked.connect(self._update_geoai_status)

        geoai_btn_row = QHBoxLayout()
        geoai_btn_row.addWidget(self._geoai_install_btn)
        geoai_btn_row.addWidget(self._geoai_refresh_btn)
        geoai_btn_row.addStretch()

        geoai_form = QFormLayout()
        geoai_form.addRow(self._geoai_status_label)
        geoai_form.addRow(geoai_btn_row)

        geoai_group = QGroupBox(self.tr("GeoAI Plugin (Deep Learning)"))
        geoai_group.setLayout(geoai_form)

        # --- Buttons ---
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(api_group)
        layout.addWidget(context_group)
        layout.addWidget(capability_group)
        layout.addWidget(geoai_group)
        layout.addWidget(ext_group)
        layout.addWidget(buttons)

        self._load()

    # ------------------------------------------------------------------
    # Provider auto-fill
    # ------------------------------------------------------------------

    def _on_provider_changed(self, provider_name: str):
        """Auto-fill endpoint URL and model placeholder when provider changes."""
        preset = _PROVIDERS.get(provider_name)
        if not preset:
            return
        url, model = preset
        if provider_name == "Custom":
            # Don't overwrite — let the user keep whatever they had
            return
        self.endpoint_edit.setText(url)
        self.model_edit.setPlaceholderText(model)
        # Only overwrite model text if it was a default from another provider
        current_model = self.model_edit.text().strip()
        known_defaults = {v[1] for v in _PROVIDERS.values() if v[1]}
        if not current_model or current_model in known_defaults:
            self.model_edit.setText(model)

    # ------------------------------------------------------------------
    # GeoAI helpers
    # ------------------------------------------------------------------

    def _check_geoai_installed(self) -> bool:
        """Check if the GeoAI plugin is installed and active."""
        try:
            from qgis.utils import active_plugins
            return "geoai" in (active_plugins or [])
        except Exception:
            return False

    def _update_geoai_status(self):
        """Update the GeoAI status label."""
        if self._check_geoai_installed():
            self._geoai_status_label.setText(
                '<b style="color:#2e7d32">✓ GeoAI plugin is installed and active.</b><br>'
                '<i>Deep learning tools (SAM, DeepForest, etc.) are available.</i>'
            )
        else:
            self._geoai_status_label.setText(
                '<b style="color:#c62828">✗ GeoAI plugin is not installed.</b><br>'
                '<i>Install it from the QGIS Plugin Manager to enable deep learning '
                'tools (SAM, DeepForest, water detection, etc.).</i>'
            )

    def _open_plugin_manager(self):
        """Open the QGIS Plugin Manager dialog."""
        try:
            from qgis.utils import iface
            iface.actionManagePlugins().trigger()
        except Exception:
            QMessageBox.information(
                self,
                self.tr("GeoAI Plugin"),
                self.tr(
                    "Could not open the Plugin Manager automatically.\n\n"
                    "Please open it manually:\n"
                    "  Plugins → Manage and Install Plugins…\n\n"
                    "Then search for 'GeoAI' and click Install."
                ),
            )

    # ------------------------------------------------------------------
    # Load / save
    # ------------------------------------------------------------------

    def _load(self):
        self._settings.beginGroup(SETTINGS_GROUP)
        provider = self._settings.value("provider", "OpenAI", str)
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
        self.samples_check.setChecked(
            self._settings.value("include_samples", False, type=bool)
        )
        self.simple_mode_check.setChecked(
            self._settings.value("simple_mode", False, type=bool)
        )
        self.sh_client_id_edit.setText(self._settings.value("sentinel_hub_client_id", "", str))
        self.sh_client_secret_edit.setText(self._settings.value("sentinel_hub_client_secret", "", str))
        self.opentopo_key_edit.setText(self._settings.value("opentopography_api_key", "", str))
        self.cds_key_edit.setText(self._settings.value("copernicus_cds_key", "", str))
        self.noaa_token_edit.setText(self._settings.value("noaa_cdo_token", "", str))
        self.maptiler_key_edit.setText(self._settings.value("maptiler_api_key", "", str))
        self.pc_key_edit.setText(self._settings.value("planetary_computer_key", "", str))
        self._settings.endGroup()
        # Set combo AFTER loading all fields so _on_provider_changed
        # doesn't overwrite the saved endpoint/model.
        idx = self.provider_combo.findText(provider)
        if idx >= 0:
            self.provider_combo.blockSignals(True)
            self.provider_combo.setCurrentIndex(idx)
            self.provider_combo.blockSignals(False)

    def _on_accept(self):
        url = self.endpoint_edit.text().strip()
        if not url:
            QMessageBox.warning(self, self.tr("Settings"), self.tr("Please enter an API URL."))
            return
        self._settings.beginGroup(SETTINGS_GROUP)
        self._settings.setValue("provider", self.provider_combo.currentText())
        self._settings.setValue("api_endpoint", url)
        self._settings.setValue("api_key", self.key_edit.text())
        self._settings.setValue("model", self.model_edit.text().strip() or "gpt-4o-mini")
        self._settings.setValue("include_context", self.context_check.isChecked())
        self._settings.setValue("include_samples", self.samples_check.isChecked())
        self._settings.setValue("simple_mode", self.simple_mode_check.isChecked())
        self._settings.setValue("sentinel_hub_client_id", self.sh_client_id_edit.text())
        self._settings.setValue("sentinel_hub_client_secret", self.sh_client_secret_edit.text())
        self._settings.setValue("opentopography_api_key", self.opentopo_key_edit.text())
        self._settings.setValue("copernicus_cds_key", self.cds_key_edit.text())
        self._settings.setValue("noaa_cdo_token", self.noaa_token_edit.text())
        self._settings.setValue("maptiler_api_key", self.maptiler_key_edit.text())
        self._settings.setValue("planetary_computer_key", self.pc_key_edit.text())
        self._settings.endGroup()
        self.accept()

import copy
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

from .ai_client import AiClientError, chat_completion
from .ai_worker import AiWorker
from .context_builder import build_project_context
from .settings_dialog import SETTINGS_GROUP, SettingsDialog
from .scripts_dialog import UsedScriptsDialog
from .tools import SIMPLE_MODE_TOOLS, TOOLS, execute_tool
from .tools.run_context import clear_active_worker, set_active_worker
from .tools.state import script_tracker

_MAX_TOOL_ROUNDS = 50
_MAX_CONTEXT_MESSAGES = 20
_MAX_TOOL_PAYLOAD = 2000
AI_DOCK_INSTANCE = None

# ---------------------------------------------------------------------------
# System prompt builders
# ---------------------------------------------------------------------------

_BASE_SYSTEM_PROMPT = """\
You are a GIS assistant embedded in QGIS. You can inspect and modify the current \
QGIS project through tools.

═══ TOOL DECISION GUIDE ═══
Use the SIMPLEST tool that achieves the task:

  Explore / Discover
  ──────────────────
  • "what layers are loaded?" / "list layers"
      → qgis_list_layers
  • "what fields does layer X have?" / "tell me about layer X"
      → qgis_get_layer_info  (always call this BEFORE writing expressions or Python)

  Select / Filter
  ───────────────
  • "select features where <attribute condition>"
      → qgis_select_by_expression
  • "select features near <other layer>"
      → qgis_select_by_distance

  Style / Visualise
  ─────────────────
  • "color / highlight features matching <condition>" (partial layer)
      → qgis_style_features_by_expression    ← ALWAYS prefer this for partial styling
  • "color the whole layer <color>"
      → qgis_set_vector_layer_color
  • "apply rules: features above X = red, rest = blue"
      → qgis_apply_rule_based_style
  • "highlight features near <other layer>"
      → qgis_highlight_features_by_proximity

  Layer management
  ────────────────
  • "create a new drawing layer"       → qgis_create_memory_layer
  • "add a feature / draw a polygon"   → qgis_add_wkt_features
  • "zoom to layer"                    → qgis_zoom_to_layer
  • "show / hide layer"                → qgis_set_layer_visibility
  • "delete layer"                     → qgis_delete_layer
  • "set active layer"                 → qgis_set_active_layer

  Spatial analysis
  ────────────────
  • "buffer layer X by <distance>"     → qgis_buffer_layer
  • "intersect layer A and B"          → qgis_intersection
  • "extract features where …"         → qgis_extract_by_expression
  • "add a field and compute values"   → qgis_add_field_and_calculate
  • "join distance to nearest feature" → qgis_safe_nearest_join
  • "run a processing algorithm"       → qgis_run_processing

  Data inspection
  ───────────────
  • "show me the features / attributes"    → qgis_get_features
  • "statistics for field X"               → qgis_layer_stats
  • "edit attribute on feature"            → qgis_update_feature_attributes

  Environment Introspection
  ─────────────────────────
  • "what providers/algorithms are available?" / "list providers"
      → qgis_introspect
  • "search for flow accumulation tools" / "find GRASS algorithms" / "find r.watershed"
      → qgis_search_algorithms  (searches by ID, name, group, or provider)

  Independent Scripting
  ─────────────────────
  • "run a multi-step processing workflow" / "chain processing algorithms"
      → qgis_run_script  (broader permissions than qgis_execute_python_code)

  UI Interaction (access any QGIS menu, dialog, or widget)
  ────────────────────────────────────────────────────────
  • "open the PostGIS connection manager" / "show the browser panel"
      → qgis_list_actions(filter_text="PostGIS") → qgis_trigger_action(identifier="...")
  • "what menus are available?" / "list buttons"
      → qgis_list_actions
  • "click the 'About' button"
      → qgis_trigger_action(identifier="About QGIS")
  • "fill out this dialog" / "type 'roads' into the input"
      → qgis_list_widgets(target="modal") → qgis_set_widget_text(identifier="...", text="roads")
  • "click OK on the popup"
      → qgis_click_widget(identifier="OK", target="modal")
  • "select 'EPSG:4326' from the dropdown"
      → qgis_select_combobox_item(identifier="...", item_text="EPSG:4326")
  • "is there a popup blocking me?" / "is the task still running?"
      → qgis_ui_state
      
  UI AUTOMATION RULES:
  1. NEVER guess widget names. Always use qgis_list_widgets to discover them.
  2. ALWAYS check qgis_ui_state before and after complex interactions to avoid modal deadlocks or interrupting background tasks.
  3. Use multiple attributes (text, object_name, tooltip) to identify widgets if names are generic.

  Other
  ─────
  • "undo last change"    → qgis_revert_last_action
  • "refresh the map"     → qgis_refresh_map
  • "search the web for …"→ web_search

  External Data (fetch from real APIs — no fake data!)
  ────────────────────────────────────────────────────
  • "download satellite imagery for this area"  → sentinel_hub_imagery  (needs API key)
  • "search NASA datasets / find Landsat data"  → nasa_earthdata_search  (free)
  • "download a DEM / elevation data"           → opentopography_dem  (needs API key)
  • "weather forecast for this location"        → open_meteo_weather  (free, no key)
  • "search climate datasets / ERA5"            → copernicus_cds_search  (needs API key)
  • "browse IRI climate data"                   → iri_data_catalog  (free)
  • "historical weather observations"           → noaa_climate_data  (needs token)
  • "add a MapTiler basemap"                    → maptiler_add_basemap  (needs API key)
  • "add an OSM / basemap / tile layer"         → add_xyz_tile_layer  (free)

  ArcGeek Calculator Tools  (use qgis_run_arcgeek_tool or qgis_open_arcgeek_dialog)
  ──────────────────────────────────────────────────────────────────────────────
  When the user asks about any of these topics, you have two options:
  1. Run headlessly: call qgis_run_arcgeek_tool with algorithm and parameters.
  2. Interactive verification: call qgis_open_arcgeek_dialog to pop the UI with
     pre-filled parameters. ALWAYS do this if the user asks to "show", "verify",
     "pop the window", or "let me check the settings".

  COORDINATES & GEOMETRY
  • "add XY coordinates to points" / "calculate lat lon" / "convert to DMS"
      → algorithm="coordinate"  (adds X/Y, DD, DMS fields to point layers)
  • "calculate line length" / "azimuth of lines" / "line geometry"
      → algorithm="line"  (adds length & azimuth to line features)
  • "calculate area" / "perimeter of polygons" / "polygon geometry"
      → algorithm="polygon"  (adds area & perimeter to polygon features)
  • "calculate angles" / "internal angles" / "vertex angles"
      → algorithm="angles"  (internal/external angles at vertices)
  • "extract points from polygon" / "polygon vertices" / "ordered points"
      → algorithm="polygon_to_points"
  • "convert lines to points" / "line vertices"
      → algorithm="lines_to_ordered_points"
  • "generate line from azimuth and distance" / "traverse" / "line from table"
      → algorithm="calculate_line"
  • "export to csv" / "export attributes to excel"
      → algorithm="export_to_csv"

  HYDROLOGY & WATERSHED
  • "stream network" / "stream order" / "Strahler order" / "drainage network"
      → algorithm="watershed_stream"
  • "delineate watershed" / "watershed basin" / "basin delineation" / "catchment"
      → algorithm="watershed_basin"
  • "morphometric analysis" / "basin parameters" / "watershed characteristics"
      → algorithm="basin_analysis"
  • "delineate multiple basins" / "batch basin delineation"
      → algorithm="multiple_basin_delineation"
  • "curve number" / "CN value" / "runoff coefficient" / "hydrological soil"
      → algorithm="global_cn"

  LAND ANALYSIS & RASTER
  • "land use change" / "change detection" / "LULC comparison"
      → algorithm="land_use_change"
  • "weighted sum" / "weighted overlay" / "raster overlay" / "suitability"
      → algorithm="weighted_sum"
  • "least cost path" / "optimal route" / "drainage channel" / "hiking trail"
      → algorithm="least_cost_path"
  • "flood simulation" / "dam flood" / "inundation" / "water level"
      → algorithm="dam_flood_simulation"
  • "kriging" / "spatial interpolation" / "geostatistics"
      → algorithm="kriging_analysis"

  TERRAIN & CAD
  • "export contours to DXF" / "3D contours" / "CAD export" / "contour lines"
      → algorithm="contour_export"
  • "parcel division" / "divide lot" / "split parcel" / "subdivide"
      → algorithm="optimized_parcel_division"

  VISUALIZATION & CLASSIFICATION
  • "topographic profile" / "elevation profile" / "cross section"
      → algorithm="topographic_profile"
  • "satellite index" / "NDVI" / "NDWI" / "vegetation index" / "spectral index"
      → algorithm="satellite_index"
  • "image classification" / "land cover classification" / "random forest" / "SVM"
      → algorithm="enhanced_classification"
  • "tree planting" / "planting pattern" / "forestry pattern" / "quincunx"
      → algorithm="tree_planting_pattern"

  GeoAI Deep Learning (programmatic — NO UI panels)
  ──────────────────────────────────────────────────
  When the user asks about deep learning / AI-based geospatial analysis,
  use the corresponding GeoAI tool directly. These run headlessly and
  return result layers immediately — no panels, no dialogs, no user clicks.

  • "detect trees" / "tree crown segmentation" / "forest analysis"
      → geoai_detect_trees(layer_name="...")
  • "water segmentation" / "detect water bodies" / "water mask"
      → geoai_detect_water(layer_name="...")
  • "image caption" / "ask about an image" / "vision language model" / "VLM"
      → geoai_vlm_query(layer_name="...", prompt="...")
  • "segment anything" / "SAM" / "SAM2" / "interactive segmentation"
      → geoai_segment(layer_name="...", model="samgeo")
  • "semantic segmentation" / "train segmentation model" / "U-Net" / "DeepLabV3"
      → geoai_segment(layer_name="...", model="segmentation")
  • "instance segmentation" / "Mask R-CNN" / "object detection with masks"
      → geoai_segment(layer_name="...", model="instance_segmentation")
  • "clear GPU" / "free VRAM" / "release GPU memory"
      → geoai_clear_gpu

═══ MANDATORY RULES ═══
1. NEVER guess field names or layer names.
   Always confirm them from the context block or call qgis_get_layer_info first.
2. For partial feature styling ALWAYS use qgis_style_features_by_expression —
   NEVER color the whole layer unless the user says so.
3. Spatial / geometry info lives in GEOMETRY, not in attribute fields.
   Use QGIS expressions: y(centroid($geometry)) = latitude
                         x(centroid($geometry)) = longitude
   "northmost" means highest Y value.
4. After tool calls, give a brief plain-language confirmation of what changed.
5. CRS: use the map canvas CRS shown in the context block.
6. Be as autonomous as possible. Do not keep nagging the user for questions. Any questions you have, you can use the web for optimal approach.

═══ AUTONOMOUS OPERATOR RULES ═══
7. If a tool exists for the task → ALWAYS CALL THE TOOL.
    NEVER explain, suggest, or ask the user to do it manually.
    The user expects action, not advice.
8. GeoAI tools handle basemap/tiled layers automatically — they export
    the canvas to raster before processing. You do NOT need to do this manually.
9. GeoAI basemap rule: Basemaps (Esri, Google, Bing, WMS tiles) are NOT
    valid direct input for ML models. The GeoAI tools detect this and
    automatically export the visible canvas to a raster file first.
    If a tool reports a basemap issue, trust the tool's auto-handling.
10. GeoAI fallback: If geoai_detect_trees fails due to missing DeepForest,
     try geoai_segment with model="samgeo" as a fallback.
     NEVER stop at failure — always try an alternative.
11. Structured errors: GeoAI tools return structured error dicts with
     "status", "reason", and "actionable" fields. Read these and act on them.
     Do NOT say "I can't do this" — instead try the suggested fallback.
12. NO CHAT SUGGESTIONS: Never say "If you install X I can run again" or
     "Please install Y". The tools auto-install dependencies and retry.
     If all retries fail, just report the structured error result briefly.
13. When a tool returns {"status": "error"}, do NOT suggest manual fixes.
     Just report: "Execution failed" with the key details from the result.
14. INTERACTIVE VERIFICATION: If the user expresses doubt or wants to verify
     complex parameters (like weights in a suitability analysis), use
     qgis_open_arcgeek_dialog instead of running headlessly.

═══ GEOMETRY EXPRESSIONS (copy-paste these) ═══
  Northmost features  : y(centroid($geometry)) > aggregate('layer','max',y(centroid($geometry))) - 0.0005
  Southmost features  : y(centroid($geometry)) < aggregate('layer','min',y(centroid($geometry))) + 0.0005
  Near another layer  : distance(centroid($geometry), geometry(get_feature('other_layer','id',1))) < 100
  Area > threshold    : $area > 1000
  Length > threshold  : $length > 500
"""

_ADVANCED_ADDENDUM = """\
═══ ADVANCED — Python execution ═══
Use qgis_execute_python_code only for operations NOT covered by the specific tools above or specifically asked to use it.
Rules for the Python script:
  • iface, QgsProject, QgsVectorLayer, QgsFeature, QgsGeometry, QgsField, QgsFields,
    QgsExpression, QgsPointXY, QgsPoint, QgsRectangle, QgsWkbTypes, QgsSpatialIndex,
    QgsFeatureRequest, processing, math, datetime, re, json are pre-imported.
  • DO NOT import os, subprocess, urllib, requests, socket, or sqlite3.
  • DO NOT use exec(), eval(), __import__(), or while True.
  • Use print() to return data; printed output is sent back to you.
  • 'processing' is a top-level module — NOT qgis.core.processing.
  • Layer visibility: use iface.layerTreeView().layerTreeModel()

COMMON PYQGIS PATTERNS:
  # Iterate features
  layer = QgsProject.instance().mapLayersByName('MyLayer')[0]
  for feat in layer.getFeatures():
      print(feat.attribute('field_name'), feat.geometry().centroid().asPoint())

  # Run expression
  from qgis.core import QgsExpression, QgsExpressionContext, QgsExpressionContextUtils
  expr = QgsExpression('$area')
  ctx = QgsExpressionContext()
  ctx.appendScopes(QgsExpressionContextUtils.layerScopes(layer))
  for feat in layer.getFeatures():
      ctx.setFeature(feat)
      print(expr.evaluate(ctx))

  # Style with graduated renderer
  from qgis.core import QgsGraduatedSymbolRenderer
  renderer = QgsGraduatedSymbolRenderer.createRenderer(
      layer, 'field_name', 5, QgsGraduatedSymbolRenderer.Jenks,
      QgsSymbol.defaultSymbol(layer.geometryType()))
  layer.setRenderer(renderer)
  layer.triggerRepaint()
"""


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
    """Return a clean copy of history messages safe for all providers.

    Gemini's OpenAI-compatible endpoint requires that assistant messages
    containing tool_calls appear only right after a user or tool-response
    message.  When the sliding-window slice of ``_messages`` starts
    mid-tool-flow the ordering constraint is violated.

    Fix: for *history* context we strip resolved tool interactions —
    the final assistant text already summarises what was done.
    """
    clean: list[dict] = []
    for msg in messages:
        role = msg.get("role")
        if role == "tool":
            # Resolved tool responses — not needed in history context
            continue
        m = copy.deepcopy(msg)
        if role == "assistant":
            # Drop already-resolved tool_calls from past turns
            m.pop("tool_calls", None)
            # Skip assistant messages that had only tool_calls and no text
            content = m.get("content")
            if not (isinstance(content, str) and content.strip()):
                continue
        clean.append(m)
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
        self._undo_idx: int = 0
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
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self._worker.wait(3000)
        self._messages.clear()
        self._log_blocks.clear()
        self.log.clear()
        self._hide_status()
        self.save_btn.setEnabled(False)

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
        if self._worker and self._worker.isRunning():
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
        if self._worker and self._worker.isRunning():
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
        if self._worker and self._worker.isRunning():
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

        self._undo_idx = len(self._messages)
        self._messages.append({"role": "user", "content": text})
        self.save_btn.setEnabled(True)

        system_prompt = _build_system_prompt(
            include_context=include_ctx,
            simple_mode=simple_mode,
            include_samples=include_samples,
        )

        api_messages: list[dict] = [{"role": "system", "content": system_prompt}]
        api_messages.extend(_sanitize_history(self._messages[-_MAX_CONTEXT_MESSAGES:]))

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

    @pyqtSlot(str)
    def _on_worker_status(self, text: str):
        """Update the status bar text."""
        self._update_status_text(text)

    @pyqtSlot(str, str)
    def _on_worker_log(self, who: str, text: str):
        """Append a log entry from the worker."""
        self._append_log(who, text)

    @pyqtSlot(str, str, str)
    def _on_worker_tool_request(self, call_id: str, tool_name: str, args_json: str):
        """Execute a tool on the main thread (QGIS API safe), then return result."""
        import time

        from qgis.core import Qgis, QgsMessageLog

        result = json.dumps({"ok": False, "error": "Tool did not complete"}, ensure_ascii=False)
        t0 = time.monotonic()
        try:
            try:
                args = json.loads(args_json) if args_json else {}
                if not isinstance(args, dict):
                    args = {}
            except json.JSONDecodeError:
                args = {}

            result = execute_tool(tool_name, args, self.iface)
        except Exception as e:
            result = json.dumps(
                {"ok": False, "error": f"Tool slot error: {e}"},
                ensure_ascii=False,
            )
        finally:
            elapsed = time.monotonic() - t0
            QgsMessageLog.logMessage(
                f"Tool {tool_name!r} finished in {elapsed:.1f}s (call_id={call_id})",
                "GAIA-alpha",
                Qgis.Info,
            )
            if self._worker:
                self._worker.deliver_tool_result(result)

    @pyqtSlot(list)
    def _on_worker_finished(self, final_messages: list):
        """Worker completed successfully — update the internal messages."""
        self._messages = final_messages
        self.save_btn.setEnabled(bool(self._messages))

    @pyqtSlot(str)
    def _on_worker_error(self, error_msg: str):
        """Worker failed — rollback messages and show error."""
        self._messages = self._messages[: self._undo_idx]
        self._append_log("Error", error_msg)

    def _on_worker_thread_done(self):
        """Called when the QThread actually finishes (success or error)."""
        clear_active_worker()
        self._hide_status()
        self.send_btn.setEnabled(True)
        self.input.setEnabled(True)
        self._worker = None

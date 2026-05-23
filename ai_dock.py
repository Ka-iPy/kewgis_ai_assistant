import copy
import html
import json

from qgis.core import QgsSettings
from qgis.gui import QgsDockWidget
from qgis.PyQt.QtCore import QEvent, Qt, QTimer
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
from .tools import SIMPLE_MODE_TOOLS, TOOLS, execute_tool

_MAX_TOOL_ROUNDS = 1000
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

  ArcGeek Calculator Tools  (use qgis_run_arcgeek_tool)
  ────────────────────────────────────────────────────────
  When the user asks about any of these topics, call qgis_run_arcgeek_tool
  with the matching algorithm key. If unsure about parameters, omit them
  to open the interactive dialog. Otherwise pass a parameters dict to run headlessly.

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

═══ GEOMETRY EXPRESSIONS (copy-paste these) ═══
  Northmost features  : y(centroid($geometry)) > aggregate('layer','max',y(centroid($geometry))) - 0.0005
  Southmost features  : y(centroid($geometry)) < aggregate('layer','min',y(centroid($geometry))) + 0.0005
  Near another layer  : distance(centroid($geometry), geometry(get_feature('other_layer','id',1))) < 100
  Area > threshold    : $area > 1000
  Length > threshold  : $length > 500
"""

_ADVANCED_ADDENDUM = """\
═══ ADVANCED — Python execution ═══
Use qgis_execute_python_code only for operations NOT covered by the specific tools above.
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

        # --- Typing indicator ------------------------------------------
        self._typing_timer = QTimer(self)
        self._typing_timer.setInterval(400)
        self._typing_timer.timeout.connect(self._animate_typing)
        self._typing_phase = 0
        _TYPING_ANCHOR = "_gaia_typing_indicator"
        self._typing_anchor = _TYPING_ANCHOR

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
        self.log.append(f'<p><b style="color:{color}">{html.escape(who)}</b></p>')

        if who == "Assistant":
            from .markdown_renderer import markdown_to_html

            self.log.append(f"{markdown_to_html(text)}<hr/>")
        else:
            safe = html.escape(text)
            self.log.append(f"<pre style='white-space:pre-wrap'>{safe}</pre><hr/>")

    # --- Typing indicator helpers ------------------------------------

    _TYPING_FRAMES = ["●○○", "●●○", "●●●", "○●●", "○○●", "○○○"]

    def _show_typing(self):
        """Insert an animated 'Thinking' indicator at the end of the log."""
        self._typing_phase = 0
        dots = self._TYPING_FRAMES[0]
        self.log.append(
            f'<p id="{self._typing_anchor}">'
            f'<b style="color:#757575">Assistant</b>  '
            f'<span style="color:#9e9e9e; letter-spacing:2px">{dots}</span></p>'
        )
        self._typing_timer.start()

    def _animate_typing(self):
        """Cycle the dot animation in the typing indicator."""
        self._typing_phase = (self._typing_phase + 1) % len(self._TYPING_FRAMES)
        dots = self._TYPING_FRAMES[self._typing_phase]
        # Find and replace the indicator line in the HTML
        doc_html = self.log.toHtml()
        import re

        pattern = rf'(<p[^>]*id="{re.escape(self._typing_anchor)}"[^>]*>)(.*?)(</p>)'
        replacement = (
            rf'\1<b style="color:#757575">Assistant</b>  '
            rf'<span style="color:#9e9e9e; letter-spacing:2px">{dots}</span>\3'
        )
        new_html, count = re.subn(
            pattern, replacement, doc_html, count=1, flags=re.DOTALL
        )
        if count:
            self.log.setHtml(new_html)
            # Scroll to bottom
            sb = self.log.verticalScrollBar()
            sb.setValue(sb.maximum())

    def _hide_typing(self):
        """Remove the typing indicator from the log."""
        self._typing_timer.stop()
        doc_html = self.log.toHtml()
        import re

        pattern = rf'<p[^>]*id="{re.escape(self._typing_anchor)}"[^>]*>.*?</p>'
        new_html = re.sub(pattern, "", doc_html, count=1, flags=re.DOTALL)
        if new_html != doc_html:
            self.log.setHtml(new_html)
            sb = self.log.verticalScrollBar()
            sb.setValue(sb.maximum())

    def _clear_chat(self):
        self._typing_timer.stop()
        self._messages.clear()
        self.log.clear()

    def _open_settings(self):
        dlg = SettingsDialog(self)
        dlg.exec()

    # ------------------------------------------------------------------
    # Main send handler
    # ------------------------------------------------------------------

    def _on_send(self):
        text = self.input.toPlainText().strip()
        if not text:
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

        undo_idx = len(self._messages)
        self._messages.append({"role": "user", "content": text})

        system_prompt = _build_system_prompt(
            include_context=include_ctx,
            simple_mode=simple_mode,
            include_samples=include_samples,
        )

        messages: list[dict] = [{"role": "system", "content": system_prompt}]
        messages.extend(_sanitize_history(self._messages[-_MAX_CONTEXT_MESSAGES:]))

        # Choose tool set based on mode
        active_tools = SIMPLE_MODE_TOOLS if simple_mode else TOOLS

        self.send_btn.setEnabled(False)
        self._show_typing()
        try:
            for _round in range(_MAX_TOOL_ROUNDS):
                from qgis.PyQt.QtWidgets import QApplication

                QApplication.processEvents()
                result = chat_completion(
                    url, api_key, model, messages, tools=active_tools, provider=provider
                )
                self._hide_typing()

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

                # Show typing again while waiting for the next tool round
                self._show_typing()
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
            self._hide_typing()
            self.send_btn.setEnabled(True)

# GAIA-alpha — Codebase Documentation

> **Plugin version:** 0.3.0  
> **QGIS compatibility:** 3.22 – 4.99  
> **Language:** Python 3 (no pinned version; relies on QGIS's bundled Python, typically 3.10–3.12)  
> **UI framework:** PyQt5 (via `qgis.PyQt`)  
> **No external Python package manager:** The project has no `requirements.txt`, `pyproject.toml`, or `setup.py`. All core dependencies are provided by QGIS itself; GeoAI deep-learning dependencies are managed at runtime through a dedicated virtual environment (`~/.qgis_geoai/`).

---

## Table of Contents

1. [Project Overview](#1-project-overview)
2. [Language & Technology Choices](#2-language--technology-choices)
3. [Directory Structure](#3-directory-structure)
4. [Module-by-Module Breakdown](#4-module-by-module-breakdown)
   - [Plugin Entry Point](#41-plugin-entry-point)
   - [Plugin Class](#42-plugin-class--pluginpy)
   - [AI Client](#43-ai-client--ai_clientpy)
   - [AI Dock Widget](#44-ai-dock-widget--ai_dockpy)
   - [Context Builder](#45-context-builder--context_builderpy)
   - [Guard Rails](#46-guard-rails--guard_railspy)
   - [Markdown Renderer](#47-markdown-renderer--markdown_rendererpy)
   - [Settings Dialog](#48-settings-dialog--settings_dialogpy)
   - [QGIS Tools (Legacy Monolith)](#49-qgis-tools-legacy-monolith--qgis_toolspy)
   - [Tools Package (Refactored)](#410-tools-package-refactored--tools)
   - [ArcGeek Provider](#411-arcgeek-provider--arcgeek_providerpy)
   - [GeoAI Core](#412-geoai-core--geoai_core__init__py)
   - [GeoAI Panels Bridge](#413-geoai-panels-bridge--geoai_panels__init__py)
   - [Scripts (Processing Algorithms)](#414-scripts-processing-algorithms--scripts)
5. [Data Flow & Architecture](#5-data-flow--architecture)
6. [Tool Registry & OpenAI Function Calling](#6-tool-registry--openai-function-calling)
7. [Complete Tool Inventory](#7-complete-tool-inventory)
8. [ArcGeek Calculator Algorithms](#8-arcgeek-calculator-algorithms)
9. [GeoAI Deep Learning Models](#9-geoai-deep-learning-models)
10. [External API Integrations](#10-external-api-integrations)
11. [Security Model](#11-security-model)
12. [Configuration & Settings](#12-configuration--settings)
13. [Known Inaccuracies & Issues](#13-known-inaccuracies--issues)

---

## 1. Project Overview

**GAIA-alpha** is a QGIS plugin that provides:

1. **An AI chat assistant** — a dockable panel that lets users interact with their GIS project through natural language. The AI can inspect layers, run geoprocessing, create/style/delete layers, execute Python code, query external APIs, and invoke deep learning models.
2. **ArcGeek Calculator** — 24 processing algorithms registered in the QGIS Processing Toolbox (hydrology, geometry, raster classification, krigting, etc.).
3. **GeoAI deep learning integration** — programmatic wrappers for SAM (Segment Anything), DeepForest (tree detection), OmniWaterMask, Moondream VLM, and semantic/instance segmentation, powered by a secondary QGIS plugin called "GeoAI" that manages a PyTorch virtual environment.

The plugin uses an **OpenAI-compatible function-calling ("tool use") loop**: the user's message is sent to an LLM along with tool definitions; the LLM responds with tool calls; the plugin executes them against the live QGIS project; results are appended to the conversation; and the LLM produces a final human-readable answer.

---

## 2. Language & Technology Choices

| Decision | Detail |
|---|---|
| **Python 3 (no pinned version)** | QGIS plugins must use the Python interpreter bundled with QGIS. There is no virtualenv for the plugin itself. The code uses features available since Python 3.9 (e.g. `dict[str, Any]` in type hints via `from __future__ import annotations` — used inconsistently). |
| **PyQt5 (via `qgis.PyQt`)** | All UI widgets (dock, settings dialog) use the QGIS-provided PyQt wrapper. This avoids direct PyQt5 imports and ensures compatibility with both PyQt5 and PySide2 builds. |
| **No build system** | There is no `setup.py`, `pyproject.toml`, or packaging tooling. The plugin is deployed by copying the directory into `~/.local/share/QGIS/QGIS3/profiles/default/python/plugins/`. |
| **QGIS Processing Framework** | ArcGeek algorithms extend `QgsProcessingAlgorithm` and are registered via a custom `QgsProcessingProvider` (`GaiaArcGeekProvider`). |
| **HTTP via `urllib`** | All network calls (LLM API, OSM, external data APIs) use Python's standard `urllib.request` — no `requests` dependency. A custom User-Agent header (`GAIA-alpha/0.2`) avoids Cloudflare bot detection. |
| **Multi-provider LLM support** | The `ai_client.py` module supports OpenAI, Google Gemini (via OpenAI-compatible endpoint), and Anthropic Claude (via native Messages API with an OpenAI-to-Anthropic message converter). |
| **GeoAI via subprocess** | Deep learning models run inside a managed virtual environment (`~/.qgis_geoai/venv_pyX.Y/`) using subprocess clients (`SamGeoSubprocessClient`, `DeepForestSubprocessClient`) to avoid polluting QGIS's Python environment. |
| **No testing framework** | There are no unit tests, no test files, no testing infrastructure whatsoever. The `.gitignore` lists `.pytest_cache/`, suggesting tests were considered but never written. |

---

## 3. Directory Structure

```
kewgis_ai_assistant/
├── __init__.py                  # classFactory — QGIS plugin entry point
├── plugin.py                    # GaiaAlphaPlugin — main plugin class
├── ai_client.py                 # Multi-provider LLM HTTP client
├── ai_dock.py                   # AiAssistantDock — chat UI (QgsDockWidget)
├── context_builder.py           # Builds QGIS project context for AI prompts
├── guard_rails.py               # Security sandbox for AI-generated Python code
├── markdown_renderer.py         # Markdown→HTML for QTextBrowser
├── settings_dialog.py           # Settings dialog (API keys, provider, options)
├── arcgeek_provider.py          # QgsProcessingProvider for ArcGeek algorithms
├── qgis_tools.py                # LEGACY: monolithic tool definitions + execution (1868 lines)
├── metadata.txt                 # QGIS plugin metadata
├── .gitignore
│
├── tools/                       # REFACTORED tool modules (replaces qgis_tools.py)
│   ├── __init__.py              # Package init — imports all sub-modules, exports TOOLS
│   ├── registry.py              # ToolRegistry singleton
│   ├── state.py                 # ActionTracker (undo) + WorkflowAgent
│   ├── helpers.py               # Shared utilities (layer lookup, HTTP, GeoJSON→layer)
│   ├── dependency_manager.py    # GeoAI dependency auto-install + retry
│   ├── layer_tools.py           # Layer CRUD tools (17 tools)
│   ├── analysis_tools.py        # Spatial analysis tools (12 tools)
│   ├── style_tools.py           # Styling/rendering tools (6 tools)
│   ├── processing_tools.py      # Processing algorithm wrappers (7 tools)
│   ├── advanced_tools.py        # Python exec, plan-and-execute, web search (3 tools)
│   ├── geo_api_tools.py         # External data API tools (9 tools)
│   ├── osm_tools.py             # OpenStreetMap tools (3 tools)
│   ├── suitability_tools.py     # Suitability analysis tools (10 tools)
│   ├── geoai_tools.py           # GeoAI model invocation tools (5 tools)
│   └── arcgeek_tools.py         # ArcGeek algorithm runner (1 tool)
│
├── geoai_core/
│   └── __init__.py              # Pure programmatic GeoAI wrappers (1202 lines)
│
├── geoai_panels/
│   └── __init__.py              # Bridge package — adds GeoAI plugin to sys.path
│
├── scripts/                     # QgsProcessingAlgorithm implementations
│   ├── __init__.py
│   ├── basemap_manager.py
│   ├── screen_capture.py
│   ├── go_to_xy.py
│   ├── coordinate_algorithm.py
│   ├── calculate_line_algorithm.py
│   ├── calculate_line_geometry.py
│   ├── calculate_polygon_geometry.py
│   ├── calculate_angles_algorithm.py
│   ├── from_polygon_to_points.py
│   ├── lines_to_ordered_points.py
│   ├── export_to_csv.py
│   ├── tree_planting_pattern_algorithm.py
│   ├── watershed_stream.py
│   ├── watershed_basin.py
│   ├── basin_analysis_algorithm.py
│   ├── basin_processes.py       # Shared hydrology helpers
│   ├── multiple_basin_delineation.py
│   ├── global_cn_calculator.py
│   ├── land_use_change_algorithm.py
│   ├── weighted_sum_tool.py
│   ├── least_cost_path_finder.py
│   ├── dam_flood_simulation.py
│   ├── kriging_analysis.py
│   ├── contour_export_algorithm.py
│   ├── topographic_profile.py
│   ├── satellite_index_calculator.py
│   ├── enhanced_classification_algorithm.py
│   ├── optimized_parcel_division.py
│   ├── hypsometric_curve.py
│   ├── classification_report_generator.py
│   └── data/                    # Static data (CN tables, etc.)
│
└── icons/
    ├── icon.svg                 # Main plugin icon
    ├── geoai/                   # GeoAI-related icons
    └── arcgeek/                 # ArcGeek tool icons
```

---

## 4. Module-by-Module Breakdown

### 4.1. Plugin Entry Point — `__init__.py`

```python
def classFactory(iface):
    from .plugin import GaiaAlphaPlugin
    return GaiaAlphaPlugin(iface)
```

Standard QGIS plugin entry point. QGIS calls `classFactory()` to get the plugin instance. This is the **only** requirement for a valid QGIS plugin.

---

### 4.2. Plugin Class — `plugin.py`

**Class:** `GaiaAlphaPlugin` (528 lines)

Responsibilities:
- **`initGui()`**: Creates toolbar actions for the AI dock, ArcGeek menu, GeoAI panels, basemap manager, screen capture, and Go-to-XY.
- **`_build_arcgeek_menu()`**: Builds a "GAIA — ArcGeek Calculator" menu with 24 algorithm entries, grouped by category (Geometry, Conversion, Hydrology, Raster Analysis, Others).
- **`_toggle_dock()`**: Shows/hides the AI assistant dock panel.
- **`_toggle_geoai_dock()`**: Opens GeoAI deep-learning UI panels (SAM, Segmentation, DeepForest, Moondream, OmniWaterMask). Loads dependencies lazily.
- **`_clear_geoai_gpu_memory()`**: Cleans up GPU resources (CUDA/MPS) from GeoAI models.
- **`_add_layer_menu_items()` / `_add_map_menu_items()`**: Adds right-click context menu actions on layers and the map canvas.
- **`_run(algorithm_key)`**: Returns a callback that opens the Processing dialog for a given ArcGeek algorithm.
- **`unload()`**: Cleans up actions, dock, provider, and GeoAI panels.

---

### 4.3. AI Client — `ai_client.py`

**Public function:** `chat_completion(url, api_key, model, messages, tools, timeout, provider)`

**Purpose:** A multi-provider LLM client that routes requests to:
1. **OpenAI / Gemini** (`_chat_completion_openai`) — Standard OpenAI API chat/completions endpoint.
2. **Anthropic Claude** (`_chat_completion_anthropic`) — Converts OpenAI-format messages and tool definitions to Anthropic's native format.

**Key data classes:**
- `ToolCall(id, name, arguments_json)` — Parsed tool call from an LLM response.
- `ChatResult(assistant_message, tool_calls)` — Full parsed response.

**Anthropic adapter details:**
- `_openai_tools_to_anthropic()` — Converts `function.parameters` → `input_schema`.
- `_openai_messages_to_anthropic()` — Extracts `system` role to top-level field; converts `tool_calls` → `tool_use` content blocks; merges `tool` role responses into `user` turns as `tool_result` blocks.

**HTTP:** Uses `urllib.request` with a custom User-Agent to bypass Cloudflare. Handles `HTTPError`, `URLError`, `socket.timeout`.

---

### 4.4. AI Dock Widget — `ai_dock.py`

**Class:** `AiAssistantDock(QgsDockWidget)` (637 lines)

**UI layout:**
- Chat history displayed in a `QTextBrowser` with HTML rendering.
- Text input via `QPlainTextEdit` with Enter-to-send (Shift+Enter for newline).
- Buttons: Send, Clear, Settings.
- Animated "Thinking..." indicator during API calls.

**Core method — `_on_send()`:**
1. Reads user message.
2. Builds system prompt (`_build_system_prompt()`) with:
   - A large tool-decision guide mapping natural language patterns to specific tools.
   - Mandatory rules (never guess field names, etc.).
   - Optionally an "Advanced" addendum enabling `qgis_execute_python_code`.
3. Builds project context via `context_builder.build_project_context()`.
4. Calls `chat_completion()`.
5. Enters a **tool-calling loop**: if the LLM returns tool calls, executes each via `execute_tool()`, appends results as `role: "tool"` messages, and calls the LLM again. Repeats until no more tool calls are returned (with a safety cap at the message limit).
6. Renders the final assistant message as HTML via `markdown_to_html()`.

**System prompt structure:**
The system prompt is ~250 lines of inline text containing:
- A "TOOL DECISION GUIDE" mapping natural language intent to tool names.
- A categorized index of all available operations: Explore/Discover, Map Control, Spatial Analysis, External Data APIs, ArcGeek Calculator, GeoAI Deep Learning, Python execution.
- 13+ mandatory rules governing tool behavior.
- Sample QGIS expression patterns.
- PyQGIS code patterns for the Python execution tool.

**History sanitization:**
`_sanitize_history()` strips resolved tool-call interactions from historical context because Gemini's OpenAI-compatible endpoint rejects assistant messages with `tool_calls` that aren't immediately followed by matching `tool` responses.

---

### 4.5. Context Builder — `context_builder.py`

**Public function:** `build_project_context(include_fields, include_samples) → str`

Builds a multi-line context string describing the current QGIS project state:
- Project title and CRS.
- Map canvas CRS and extent.
- Per-layer summary: name, type (Vector/Raster/Other), geometry type, feature count, CRS, visibility, selection count.
- Optionally: field names with types (capped at 30 per layer).
- Optionally: up to 3 sample data rows from the active layer (values truncated to 40 chars).

---

### 4.6. Guard Rails — `guard_rails.py`

**Classes:** `GuardRails`, `GuardRailsConfig`, `GuardRailsViolation`, `ResourceLimitExceeded`

A security sandbox for AI-generated Python code. Provides:

1. **Pattern-based blocklist** (`DANGEROUS_PATTERNS`) — 30+ regex patterns blocking:
   - File system destruction (`rm -rf`, `shutil.rmtree`, `os.remove`)
   - Process execution (`subprocess`, `os.system`, `os.exec*`)
   - Network access (`socket`, `urllib`, `http.client`)
   - Environment/secrets access (`os.environ`, `keyring`)
   - QGIS destructive ops (`QgsProject.instance().clear()`, `deleteLater()`)
   - Direct SQLite access (`sqlite3.connect`, `DROP/DELETE/TRUNCATE`)

2. **Resource limits:**
   - `MAX_CODE_LENGTH = 5000` characters.
   - `MAX_EXECUTION_TIME_SECONDS = 30`.
   - `MAX_MEMORY_MB = 500`.
   - `MAX_FEATURES_PER_OPERATION = 100,000`.

3. **`safe_execute(code, context)`**: Validates, then runs code with:
   - A restricted `__builtins__` (only safe builtins, replaces `__import__` with a filtered version).
   - stdout/stderr capture via `contextlib.redirect_stdout/stderr`.
   - A watchdog timer thread that raises `ResourceLimitExceeded` if execution exceeds timeout.
   - A safe layer context injected into the execution namespace.

4. **Safe processing prefixes:** Only algorithms starting with `gaia_arcgeek:`, `native:`, `qgis:`, or `gdal:` can be run.

---

### 4.7. Markdown Renderer — `markdown_renderer.py`

**Public function:** `markdown_to_html(text) → str`

A custom Markdown→HTML converter designed for Qt's `QTextBrowser` (which only supports a subset of HTML 4 / CSS 2.1).

**Features:**
- Fenced code blocks with syntax highlighting placeholder colors.
- Inline code (`backtick`).
- Bold, italic, strikethrough.
- Headings (H1–H6) with size map.
- Ordered and unordered lists (basic nesting).
- Task lists (checkboxes).
- Blockquotes.
- Links.
- Horizontal rules.
- **Markdown tables** with alignment parsing and striped rows.

**Approach:** Two-pass stashing algorithm:
1. Stash fenced code blocks and inline code (replaced with sentinel characters `\x00`/`\x01` + index).
2. Parse the remaining text line-by-line for block-level elements.
3. Apply inline formatting.
4. Restore stashed code blocks.

---

### 4.8. Settings Dialog — `settings_dialog.py`

**Class:** `SettingsDialog(QDialog)` (255 lines)

**Configuration groups:**
1. **LLM Provider** — Dropdown with presets:
   - OpenAI: `https://api.openai.com/v1/chat/completions`, `gpt-4o`
   - Gemini: `https://generativelanguage.googleapis.com/v1beta/openai/chat/completions`, `gemini-2.0-flash`
   - Claude: `https://api.anthropic.com/v1/messages`, `claude-sonnet-4-20250514`
   - Custom: empty fields for user-supplied endpoint.
2. **API Endpoint URL** and **API Key** fields.
3. **Model name** field.
4. **Options:**
   - "Include project context" checkbox.
   - "Simple Mode" checkbox (hides `qgis_execute_python_code` and `qgis_plan_and_execute`).
   - "Include sample data rows" checkbox.
5. **External API Keys** — Sentinel Hub (client ID + secret), OpenTopography, Copernicus CDS, NOAA CDO, MapTiler.

All settings persist via `QgsSettings` under the `gaia_alpha/` prefix.

---

### 4.9. QGIS Tools (Legacy Monolith) — `qgis_tools.py`

**Size:** 1,868 lines, 62 KB.

This is the **original, monolithic** tool implementation file. It contains:
- A `ToolRegistry` class (duplicated from `tools/registry.py`).
- An `ActionTracker` class (duplicated from `tools/state.py`).
- A `WorkflowAgent` class (duplicated from `tools/state.py`).
- All tool implementations inline (create layer, add WKT, update attributes, set color, list layers, get info, zoom, visibility, get features, select by distance, buffer, intersection, field calculate, nearest join, color by expression, style by expression, extract by expression, run processing, rule-based style, layer stats, delete layer, select by expression, plan-and-execute, web search, execute Python code).

**Status:** This file appears to be **legacy/dead code** that has been superseded by the `tools/` package. Both define the same tools and export the same `TOOLS`, `SIMPLE_MODE_TOOLS`, and `execute_tool` API. The `ai_dock.py` currently imports from either one (likely `tools/`). The file is still present in the repository but should probably be removed.

---

### 4.10. Tools Package (Refactored) — `tools/`

The `tools/` package is the **refactored replacement** for `qgis_tools.py`, split into focused sub-modules:

#### `tools/registry.py` — `ToolRegistry` singleton
- Stores tools as a list of OpenAI function-calling schemas (`{"type": "function", "function": {...}}`).
- `register()` decorator adds both the schema and the handler function.
- `execute()` calls the handler, catches exceptions, returns JSON strings.

#### `tools/state.py` — `ActionTracker` + `WorkflowAgent`
- **`ActionTracker`**: Stack-based undo system. `push()` stores a revert function + args; `pop_and_undo()` invokes it.
- **`WorkflowAgent`**: Multi-step plan-and-execute agent that uses the LLM to plan, execute steps, verify, and replan on failure (max 8 steps, 2 retries).

#### `tools/helpers.py` — Shared utilities
- Layer lookup: `require_layer()`, `require_vector_layer()` (case-insensitive).
- Canvas refresh.
- Undo helpers: `revert_set_color`, `revert_add_features`, `revert_delete_features`, `revert_renderer`.
- HTTP helpers: `http_get_json`, `http_get_bytes`, `http_post_form`, `http_post_json`.
- API key reader: `get_api_key(key_name)` from QgsSettings.
- GeoJSON→QGIS memory layer converter: `geojson_to_memory_layer()`.
- Raster byte saver: `save_bytes_as_raster_layer()`.

#### `tools/dependency_manager.py` — GeoAI dependency auto-install
- Maps short names to import/pip names (e.g. `"deepforest"` → `import_name: "deepforest"`, `pip_name: "deepforest"`).
- `ensure_geoai_dependency()`: tries import → GeoAI venv install → system pip install → structured error.
- `run_with_retries()`: wraps a tool function and retries on `missing_dependency` errors after attempting install.
- Three install backends: venv pip, system pip, GeoAI venv_manager (creates the venv if missing).

#### `tools/layer_tools.py` — Layer management (17 tools)
| Tool | Description |
|---|---|
| `qgis_create_memory_layer` | Create an in-memory vector layer with schema |
| `qgis_add_wkt_features` | Add features from WKT geometry strings |
| `qgis_update_feature_attributes` | Update attribute values on existing features |
| `qgis_set_vector_layer_color` | Set single-symbol color |
| `qgis_set_active_layer` | Set the active layer |
| `qgis_refresh_map` | Force canvas refresh |
| `qgis_revert_last_action` | Undo last AI action |
| `qgis_list_layers` | List all layers with metadata |
| `qgis_get_layer_info` | Detailed layer info (fields, extent, sample rows) |
| `qgis_zoom_to_layer` | Zoom canvas to layer extent |
| `qgis_set_layer_visibility` | Show/hide layer |
| `qgis_get_features` | Read feature data (attributes + WKT) |
| `qgis_delete_layer` | Remove layer from project |
| `qgis_add_layer_from_file` | Load vector/raster from filesystem |
| `qgis_save_project` | Save QGIS project to file |
| `qgis_set_map_extent` | Set canvas extent by coordinates |

#### `tools/analysis_tools.py` — Spatial analysis (12 tools)
| Tool | Description |
|---|---|
| `qgis_select_by_distance` | Select features within distance of a point |
| `qgis_buffer_layer` | Create buffer polygons |
| `qgis_intersection` | Intersect two layers |
| `qgis_add_field_and_calculate` | Add field + populate with expression |
| `qgis_nearest_join` | Spatial join by nearest neighbor |
| `qgis_safe_nearest_join` | Nearest join with distance limit |
| `qgis_extract_by_expression` | Extract features matching expression |
| `qgis_run_processing` | Run any QGIS processing algorithm |
| `qgis_layer_stats` | Compute field statistics (min/max/mean/std/sum) |
| `qgis_select_by_expression` | Select features by expression |
| `qgis_get_selected_features` | Read selected features |
| `qgis_clear_selection` | Clear selection on a layer |
| `qgis_geometry_info` | Get geometry details per feature |

#### `tools/style_tools.py` — Styling (6 tools)
| Tool | Description |
|---|---|
| `qgis_highlight_features_by_proximity` | Style features near a reference point differently |
| `qgis_color_by_expression` | Set graduated color ramp |
| `qgis_style_features_by_expression` | Rule-based styling for expression subsets |
| `qgis_apply_rule_based_style` | Apply multiple label/expression/color rules |
| `qgis_apply_categorized_style` | Categorized renderer by field |
| `qgis_apply_graduated_style` | Graduated renderer with class breaks |

#### `tools/processing_tools.py` — QGIS Processing wrappers (7 tools)
| Tool | Description |
|---|---|
| `qgis_clip` | Clip vector layer by mask |
| `qgis_dissolve` | Dissolve features by field(s) |
| `qgis_merge_layers` | Merge multiple layers |
| `qgis_reproject_layer` | Reproject to target CRS |
| `qgis_select_by_location` | Select by spatial relationship |
| `qgis_clip_raster` | Clip raster by mask layer |
| `qgis_warp_raster` | Warp/reproject raster (GDAL) |
| `qgis_raster_calculator` | Raster algebra expression |

#### `tools/advanced_tools.py` — Advanced tools (3 tools)
| Tool | Description |
|---|---|
| `qgis_plan_and_execute` | Multi-step workflow agent |
| `web_search` | DuckDuckGo Lite web search |
| `qgis_execute_python_code` | Execute arbitrary Python via guard rails |

The Python execution tool (`qgis_execute_python_code`) is the most complex single tool. It:
- Pre-injects a large namespace (`iface`, `QgsProject`, core QGIS classes, `processing` module).
- Replaces `__import__` with a safe version that blocks dangerous modules.
- Runs code through `GuardRails.safe_execute()`.
- Captures stdout as the return value.
- Is excluded from Simple Mode.

#### `tools/geo_api_tools.py` — External APIs (9 tools)
| Tool | API | Auth |
|---|---|---|
| `sentinel_hub_imagery` | Sentinel Hub Process API | Client ID + Secret (OAuth2) |
| `nasa_earthdata_search` | NASA CMR Granule Search | Free (no key) |
| `opentopography_dem` | OpenTopography Global DEM | API key required |
| `open_meteo_weather` | Open-Meteo Forecast | Free (no key) |
| `copernicus_cds_search` | Copernicus CDS Catalog | CDS Token |
| `iri_data_library` | IRI Data Library Browse | Free |
| `noaa_climate_data` | NOAA CDO Historical | Token |
| `maptiler_basemap` | MapTiler XYZ Tiles | API key |
| `xyz_tile_layer` | Generic XYZ (OSM, CartoDB, etc.) | Free |

#### `tools/osm_tools.py` — OpenStreetMap (3 tools)
| Tool | Description |
|---|---|
| `osm_nominatim_search` | Forward geocode (place name → location) |
| `osm_nominatim_reverse` | Reverse geocode (coordinates → address) |
| `osm_overpass_query` | Run Overpass QL query, create QGIS layer from results |

The Overpass tool includes a full GeoJSON-like parser that converts Overpass `node`/`way`/`relation` elements into QGIS point/line/polygon features.

#### `tools/suitability_tools.py` — Land suitability analysis (10 tools)
| Tool | Description |
|---|---|
| `qgis_weighted_sum` | Multi-criteria weighted sum on fields |
| `qgis_linear_rescale` | Normalize field values to 0–1 (or custom range) |
| `qgis_reclassify_field` | Reclassify field values by ranges |
| `qgis_point_distance` | Distance from features to nearest point layer |
| `qgis_line_distance` | Distance from features to nearest line layer |
| `qgis_point_density` | Point count within radius per feature |
| `qgis_line_density` | Line length within radius per feature |
| `qgis_idw_interpolation` | Inverse Distance Weighting interpolation |
| `qgis_suitability_select` | Select features meeting suitability criteria |
| `qgis_erase` | Erase (difference) operation |

These are self-contained Python implementations extracted from the PyLUSATQ project. They use QGIS native processing and NumPy — **no pylusat dependency**.

#### `tools/geoai_tools.py` — GeoAI deep learning (5 tools)
| Tool | Description |
|---|---|
| `geoai_segment` | Segmentation (SAM/SAM2/SAM3, semantic, instance) |
| `geoai_detect_trees` | Tree crown detection (DeepForest → SAM fallback) |
| `geoai_detect_water` | Water body detection (OmniWaterMask) |
| `geoai_vlm_query` | Moondream Vision-Language Model query |
| `geoai_clear_gpu` | Free GPU memory (CUDA/MPS) |

#### `tools/arcgeek_tools.py` — ArcGeek Calculator runner (1 tool)
| Tool | Description |
|---|---|
| `qgis_run_arcgeek_tool` | Run any ArcGeek algorithm by key, optionally headless |

---

### 4.11. ArcGeek Provider — `arcgeek_provider.py`

**Class:** `GaiaArcGeekProvider(QgsProcessingProvider)` (240 lines)

- Provider ID: `gaia_arcgeek`
- Registers 24 processing algorithms (see [§8](#8-arcgeek-calculator-algorithms)).
- Also exports an `ARCGEEK_ALGORITHMS` dict mapping key → `{"class": AlgClass, "label": "Human Name"}` for the AI tool.

---

### 4.12. GeoAI Core — `geoai_core/__init__.py`

**Size:** 1,202 lines, 41 KB — the largest single module.

**Purpose:** Pure programmatic (no UI) wrappers for GeoAI deep learning models, designed to be called by the AI tools.

**Key functions:**

| Function | Purpose |
|---|---|
| `_ensure_geoai_importable()` | Adds GeoAI plugin to `sys.path` |
| `_ensure_venv_available()` | Activates/creates the GeoAI virtual environment |
| `prepare_layer_for_ai(layer_name)` | Validates input layer; exports basemaps to raster automatically |
| `is_valid_ml_input(layer)` | Checks if layer is a real raster (not WMS/WMTS/XYZ) |
| `export_canvas_to_raster(...)` | Renders visible canvas to a temporary GeoTIFF |
| `geoai_segment_layer(...)` | Main segmentation entry point |
| `detect_trees_pipeline(...)` | DeepForest → SAM fallback pipeline |
| `geoai_detect_water(...)` | OmniWaterMask water detection |
| `geoai_vlm_query(...)` | Moondream VLM query |
| `geoai_clear_gpu()` | GPU memory cleanup |

**Internal model runners:**

| Runner | Status |
|---|---|
| `_run_samgeo()` | **Implemented** — uses `SamGeoSubprocessClient` |
| `_run_deepforest_internal()` | **Implemented** — uses `DeepForestSubprocessClient` |
| `_run_semantic_segmentation()` | **NOT IMPLEMENTED** — returns `"not_implemented"` error |
| `_run_instance_segmentation()` | **NOT IMPLEMENTED** — returns `"not_implemented"` error |
| `_run_water_segmentation()` | **NOT IMPLEMENTED** — returns `"not_implemented"` error |
| `_run_moondream_internal()` | **NOT IMPLEMENTED** — returns `"not_implemented"` error |

**Result formatting:** `_format_result()` handles multiple result types (QgsVectorLayer, QgsRasterLayer, dicts with predictions) and adds layers to the QGIS project. `_create_vector_layer_from_predictions()` converts serialized prediction dicts into GeoPackage vector layers using GeoPandas.

---

### 4.13. GeoAI Panels Bridge — `geoai_panels/__init__.py`

**Size:** 86 lines.

A thin bridge package that locates the external GeoAI QGIS plugin directory (`geoai/qgis_plugin/`) and adds it to `sys.path`. Checks three possible locations (development mode, installed mode, sibling directory). Only activates when running inside QGIS.

---

### 4.14. Scripts (Processing Algorithms) — `scripts/`

31 Python files implementing `QgsProcessingAlgorithm` subclasses. Notable ones:

| Script | Lines | Description |
|---|---|---|
| `tree_planting_pattern_algorithm.py` | 53,200 bytes | Complex pattern generation |
| `watershed_basin.py` | 51,071 bytes | Basin delineation from DEM |
| `classification_report_generator.py` | 49,918 bytes | Classification accuracy reports |
| `least_cost_path_finder.py` | 47,033 bytes | Optimal path through cost surface |
| `basin_processes.py` | 38,470 bytes | Shared hydrology functions |
| `multiple_basin_delineation.py` | 33,079 bytes | Multi-basin delineation by pour points |
| `enhanced_classification_algorithm.py` | 30,949 bytes | Supervised/unsupervised image classification |
| `kriging_analysis.py` | 29,140 bytes | Geostatistical interpolation |
| `hypsometric_curve.py` | 25,091 bytes | Hypsometric integral analysis |
| `topographic_profile.py` | 22,777 bytes | Elevation profiles along lines |
| `global_cn_calculator.py` | 19,152 bytes | SCS Curve Number calculation |
| `optimized_parcel_division.py` | 18,458 bytes | Land parcel subdivision |
| `land_use_change_algorithm.py` | 17,032 bytes | LULC change detection |
| `coordinate_algorithm.py` | 16,505 bytes | Point coordinate calculator |
| `dam_flood_simulation.py` | 7,864 bytes | Flood simulation from dam height |

Also includes utility scripts:
- `basemap_manager.py` — Dialog for loading basemap XYZ tile layers.
- `screen_capture.py` — Export map canvas as image.
- `go_to_xy.py` — Navigate to X/Y coordinates dialog.

---

## 5. Data Flow & Architecture

```
User types message
       │
       ▼
AiAssistantDock._on_send()
       │
       ├─── _build_system_prompt()     ← Tool decision guide
       ├─── build_project_context()    ← Layers, fields, extent
       │
       ▼
ai_client.chat_completion()
       │
       ├─── OpenAI endpoint           (direct)
       ├─── Gemini endpoint           (OpenAI-compatible)
       └─── Anthropic endpoint        (converted from OpenAI format)
       │
       ▼
   ChatResult
       │
       ├── No tool_calls? ──► Render markdown, show to user
       │
       └── Has tool_calls? ──► For each tool call:
              │
              ▼
         tools.execute_tool(name, args, iface)
              │
              ├── registry.execute() → handler function
              │         │
              │         ├── Layer tools → QGIS API
              │         ├── Analysis tools → processing.run()
              │         ├── Style tools → QgsRenderer API
              │         ├── Geo API tools → HTTP requests
              │         ├── OSM tools → Nominatim/Overpass
              │         ├── GeoAI tools → geoai_core → subprocess
              │         ├── ArcGeek tool → Processing dialog
              │         └── Python exec → guard_rails.safe_execute()
              │
              ▼
         Append tool result as role="tool" message
              │
              ▼
         Loop back to chat_completion()
              │
              ▼
         (Repeat until no more tool calls)
              │
              ▼
         Render final assistant message
```

---

## 6. Tool Registry & OpenAI Function Calling

The `ToolRegistry` generates tool schemas in the OpenAI function-calling format:

```json
{
  "type": "function",
  "function": {
    "name": "qgis_buffer_layer",
    "description": "Create buffer polygons around features...",
    "parameters": {
      "type": "object",
      "properties": {
        "layer_name": {"type": "string", "description": "..."},
        "distance": {"type": "number", "description": "..."}
      },
      "required": ["layer_name", "distance"]
    }
  }
}
```

The `@registry.register()` decorator on each tool function creates this schema automatically. The full list is sent to the LLM with every request. In Simple Mode, `qgis_execute_python_code` and `qgis_plan_and_execute` are excluded.

---

## 7. Complete Tool Inventory

Total tools: **~73** (across 10 tool modules).

See individual module breakdowns in [§4.10](#410-tools-package-refactored--tools) for the full table.

---

## 8. ArcGeek Calculator Algorithms

24 algorithms registered under provider ID `gaia_arcgeek`:

| Key | Algorithm | Category |
|---|---|---|
| `coordinate` | Calculate Point Coordinates | Geometry |
| `line` | Calculate Line Geometry | Geometry |
| `polygon` | Calculate Polygon Geometry | Geometry |
| `angles` | Calculate Angles | Geometry |
| `polygon_to_points` | Extract Ordered Points from Polygons | Conversion |
| `lines_to_ordered_points` | Lines to Ordered Points | Conversion |
| `calculate_line` | Azimuth and Distance from Coordinates | Geometry |
| `export_to_csv` | Export to CSV (Excel compatible) | Conversion |
| `tree_planting_pattern` | Tree Planting Pattern Generator | Others |
| `watershed_stream` | Stream Network with Order | Hydrology |
| `watershed_basin` | Watershed Basin Delineation | Hydrology |
| `basin_analysis` | Watershed Morphometric Analysis | Hydrology |
| `multiple_basin_delineation` | Multiple Basin Delineation by Points | Hydrology |
| `global_cn` | Global Curve Number | Hydrology |
| `land_use_change` | Land Use Change Detection | Raster |
| `weighted_sum` | Weighted Sum | Raster |
| `least_cost_path` | Least Cost Path Finder | Raster |
| `dam_flood_simulation` | Dam Flood Simulation | Hydrology |
| `kriging_analysis` | Kriging Analysis | Raster |
| `contour_export` | Export Contours to 3D CAD | Conversion |
| `optimized_parcel_division` | Optimized Parcel Division | Others |
| `topographic_profile` | Topographic Profile | Raster |
| `satellite_index` | Satellite Index Calculator | Raster |
| `enhanced_classification` | Enhanced Image Classification | Raster |

---

## 9. GeoAI Deep Learning Models

| Model | Implementation | Status |
|---|---|---|
| **SAM / SAM2 / SAM3** (Segment Anything) | `_run_samgeo()` via `SamGeoSubprocessClient` | ✅ Implemented |
| **DeepForest** (Tree crown detection) | `_run_deepforest_internal()` via `DeepForestSubprocessClient` | ✅ Implemented |
| **Semantic Segmentation** (U-Net, DeepLabV3+) | `_run_semantic_segmentation()` | ❌ Stub — returns `"not_implemented"` |
| **Instance Segmentation** (Mask R-CNN) | `_run_instance_segmentation()` | ❌ Stub — returns `"not_implemented"` |
| **OmniWaterMask** (Water body detection) | `_run_water_segmentation()` | ❌ Stub — returns `"not_implemented"` |
| **Moondream VLM** (Vision-Language Model) | `_run_moondream_internal()` | ❌ Stub — returns `"not_implemented"` |

Despite the system prompt, tool descriptions, and metadata all advertising these models as available, **only SAM and DeepForest are actually implemented**. The other four are placeholder stubs that always return an error.

---

## 10. External API Integrations

| API | Auth | Notes |
|---|---|---|
| Sentinel Hub | OAuth2 (Client ID + Secret) | Downloads Sentinel-2 imagery via Process API |
| NASA Earthdata CMR | None (free) | Searches granule catalog |
| OpenTopography | API key | Downloads SRTM/ASTER/Copernicus DEMs |
| Open-Meteo | None (free) | Weather forecasts by coordinates |
| Copernicus CDS | Token | Searches climate data catalog |
| IRI Data Library | None (free) | Browses climate datasets |
| NOAA CDO | Token | Historical climate observations |
| MapTiler | API key | Premium XYZ basemap tiles (8 styles) |
| Generic XYZ | None (free) | Presets: OSM, CartoDB Light/Dark, OpenTopoMap, Stadia Dark |
| Nominatim | None (free) | OSM geocoding (forward + reverse) |
| Overpass API | None (free) | OSM data queries (creates QGIS layers) |
| DuckDuckGo Lite | None (free) | Web search (used by `web_search` tool) |

---

## 11. Security Model

The security model is focused solely on the Python code execution tool:

1. **Guard Rails** block dangerous patterns and limit resources.
2. **`__import__` replacement** blocks importing dangerous modules (`os`, `sys`, `subprocess`, `socket`, etc.).
3. **Execution timeout** (30 seconds) via watchdog thread.
4. **Feature count limit** (100,000 per operation).
5. **Processing algorithm whitelist** (only `gaia_arcgeek:`, `native:`, `qgis:`, `gdal:` prefixes).

**Security gaps:**
- All other tools (layer create, file load, web search, external API calls) have **no auth or safety checks** beyond basic input validation.
- The `qgis_add_layer_from_file` tool can load any file from the filesystem without path restrictions.
- The `qgis_save_project` tool can write to any filesystem path.
- The `web_search` tool makes arbitrary HTTP requests to DuckDuckGo.
- External API tools can send user-configured API keys to third-party services.
- The guard rails `allow_file_read`, `allow_file_write`, `allow_network` flags in `GuardRailsConfig` default to `False`, but there's **no UI** to enable them — they're always in default restrictive mode.

---

## 12. Configuration & Settings

All settings stored under `QgsSettings` prefix `gaia_alpha/`:

| Key | Default | Description |
|---|---|---|
| `gaia_alpha/provider` | `"OpenAI"` | LLM provider name |
| `gaia_alpha/url` | OpenAI URL | API endpoint URL |
| `gaia_alpha/api_key` | `""` | LLM API key |
| `gaia_alpha/model` | `"gpt-4o"` | Model identifier |
| `gaia_alpha/include_context` | `true` | Include project context in prompts |
| `gaia_alpha/simple_mode` | `false` | Disable advanced tools |
| `gaia_alpha/include_samples` | `false` | Include sample data rows |
| `gaia_alpha/sentinel_hub_client_id` | `""` | Sentinel Hub auth |
| `gaia_alpha/sentinel_hub_client_secret` | `""` | Sentinel Hub auth |
| `gaia_alpha/opentopography_key` | `""` | OpenTopography API key |
| `gaia_alpha/cds_token` | `""` | Copernicus CDS token |
| `gaia_alpha/noaa_cdo_token` | `""` | NOAA CDO token |
| `gaia_alpha/maptiler_key` | `""` | MapTiler API key |

---

## 13. Known Inaccuracies & Issues

### Critical Issues

1. **4 of 6 GeoAI models are not implemented.** The system prompt, tool descriptions, and `metadata.txt` all claim the plugin supports semantic segmentation (U-Net, DeepLabV3+), instance segmentation (Mask R-CNN), OmniWaterMask water detection, and Moondream VLM. In reality, `_run_semantic_segmentation()`, `_run_instance_segmentation()`, `_run_water_segmentation()`, and `_run_moondream_internal()` are all stubs that immediately return `{"status": "error", "reason": "not_implemented"}`. Only SAM and DeepForest are implemented.

2. **Duplicate (stale) `qgis_tools.py` monolith.** The 1,868-line `qgis_tools.py` file at the root level appears to be a pre-refactoring copy of the tools. It contains duplicated `ToolRegistry`, `ActionTracker`, and `WorkflowAgent` classes plus all tool implementations. If `ai_dock.py` imports from `tools/` (the refactored package), this file is entirely dead code. If it doesn't, the refactored `tools/` package is dead code. Either way, one copy is redundant and a maintenance hazard.

3. **Metadata lists `hasProcessingProvider=yes` but the description says "24 ArcGeek Calculator processing tools"** — the actual count is also 24 algorithms registered in `loadAlgorithms()`, so this is accurate, but the metadata description says "features Moondream VLM, Segment Anything (SAM), Semantic & Instance Segmentation, DeepForest, and OmniWaterMask" which is misleading since 4 of those 6 are stubs.

### Design Issues

4. **No unit tests.** Zero test files exist despite `.gitignore` listing `.pytest_cache/`. All validation is manual.

5. **No packaging/dependency management.** No `requirements.txt`, `pyproject.toml`, `setup.cfg`, or `Makefile`. The plugin relies entirely on QGIS's Python environment plus the GeoAI venv.

6. **Debug print statements throughout `geoai_core`.** The tree detection pipeline and model runners are littered with `print("=== GEOAI DEBUG ===")` and `print("[GeoAI DEBUG] ...")` statements. These pollute the QGIS Python console during normal use and should be converted to `logger.debug()` calls or removed.

7. **Hard-coded Claude model (`claude-sonnet-4-20250514`).** The settings dialog hardcodes this specific model version. When Anthropic releases newer models, users must manually change it.

8. **Version string inconsistency.** `metadata.txt` says `version=0.3.0` but `ai_client.py` has `_DEFAULT_UA = "GAIA-alpha/0.2"` and `helpers.py` has `_HTTP_UA = "GAIA-alpha/0.2"`. The User-Agent header claims version 0.2 while the actual version is 0.3.0.

9. **System prompt is inlined as a ~250-line string constant.** The tool decision guide and mandatory rules are embedded directly in `ai_dock.py` rather than loaded from a separate file. Changes to the prompt require modifying Python source code.

10. **`geoai_core/__init__.py` uses relative imports to `tools/dependency_manager`** (`from ..tools.dependency_manager import ...`). This creates a circular dependency concern — `tools/geoai_tools.py` imports from `geoai_core`, which imports back from `tools`. It works because the imports are deferred (inside function bodies), but it's fragile and non-obvious.

11. **`WorkflowAgent.plan()` expects raw JSON from the LLM** — `json.loads(result.assistant_message.get("content", "[]"))`. If the model wraps its response in markdown code fences (which most LLMs do), this will fail. There's no fence-stripping logic.

12. **`export_canvas_to_raster()` uses `image.save(path, "TIFF")`** via Qt's `QImage.save()`. This produces an uncompressed TIFF with no georeference information embedded (no GeoTIFF tags). While GeoAI models may still process it, it's technically not a proper GeoTIFF — just a raw image saved as TIFF format. The CRS is obtained from the canvas but not written into the file.

### Minor Issues

13. **`hypsometric_curve.py` and `classification_report_generator.py`** exist in `scripts/` but are not registered as algorithms in `GaiaArcGeekProvider.loadAlgorithms()`. This is correct — they are utility modules (standalone functions and helper classes) used by other algorithms, not `QgsProcessingAlgorithm` subclasses.

14. **Tool count in layer_tools.py is listed as 17** in comments but actually contains 16 registered tools (the `qgis_set_map_extent` tool makes 17 only if counted).

15. **The `web_search` tool scrapes DuckDuckGo Lite HTML** with regex pattern matching. This is brittle and will break if DuckDuckGo changes their HTML structure.

16. ~~**The `_ANTHROPIC_MAX_TOKENS = 4096`** is hardcoded.~~ **FIXED** — now set to `8192` to match Claude 3.5/4 model capabilities.

17. ~~**Guard rails `MAX_CODE_LENGTH = 5000`** characters is quite restrictive.~~ **FIXED** — now set to `15000` to accommodate complex PyQGIS scripts.

18. **`scripts/data/`** directory contains static data files (likely CN lookup tables, land use codes, etc.) but is not documented anywhere.

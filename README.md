# GAIA-alpha

**GAIA-alpha** is an AI-powered QGIS plugin that provides a chat assistant, the ArcGeek Calculator, and GeoAI deep learning integration to enhance your GIS workflows.

## Features

1. **AI Chat Assistant**: A dockable panel that lets you interact with your GIS project through natural language. The AI can inspect layers, run geoprocessing, create/style/delete layers, execute Python code, query external APIs, and invoke deep learning models.
2. **ArcGeek Calculator**: 24 processing algorithms registered in the QGIS Processing Toolbox (hydrology, geometry, raster classification, kriging, etc.).
3. **GeoAI Deep Learning Integration**: Programmatic wrappers for SAM (Segment Anything) and DeepForest (tree detection), powered by a secondary QGIS plugin called "GeoAI".

## Compatibility

- **QGIS compatibility:** 3.22 – 4.99
- **Language:** Python 3 (relies on QGIS's bundled Python)
- **UI framework:** PyQt5 (via `qgis.PyQt`)

## Installation

The plugin has no external Python package manager dependencies (`requirements.txt`, `pyproject.toml`, etc.). All core dependencies are provided by QGIS itself. GeoAI deep-learning dependencies are managed at runtime through a dedicated virtual environment (`~/.qgis_geoai/`).

To install, copy the `kewgis_ai_assistant` directory into your QGIS plugins folder:
`~/.local/share/QGIS/QGIS3/profiles/default/python/plugins/`

## Usage

Once installed and enabled in QGIS, you can access GAIA-alpha via the toolbar or the "GAIA — ArcGeek Calculator" menu.

- **AI Assistant**: Open the AI dock panel to start chatting. You can configure your preferred LLM provider (OpenAI, Gemini, Claude) in the Settings dialog.
- **ArcGeek Calculator**: Access the 24 algorithms from the GAIA menu.
- **GeoAI**: Use the GeoAI panels to run deep learning models like SAM and DeepForest directly on your map canvas.

## Configuration

Configure the plugin via the Settings dialog:
- Set your LLM Provider and API keys.
- Enable/disable advanced tools (like Python execution) using "Simple Mode".
- Configure external API keys for services like Sentinel Hub, OpenTopography, MapTiler, etc.

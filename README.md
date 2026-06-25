# GAIA-alpha

GAIA-alpha is an AI-powered QGIS plugin that provides a chat assistant, the ArcGeek Calculator, and GeoAI deep learning integration to enhance your GIS workflows.

## Features

### AI Chat Assistant

A dockable panel that lets you interact with your GIS project through natural language. The AI can:

* Inspect layers
* Run geoprocessing operations
* Create, style, and delete layers
* Execute Python code
* Query external APIs
* Invoke deep learning models

### ArcGeek Calculator

Includes **24 processing algorithms** registered in the QGIS Processing Toolbox, covering:

* Hydrology
* Geometry operations
* Raster classification
* Kriging
* And more

### GeoAI Deep Learning Integration

Provides programmatic wrappers for:

* **SAM (Segment Anything Model)**
* **DeepForest (tree detection)**

These capabilities are powered by a companion QGIS plugin called **GeoAI**.

## Compatibility

| Component    | Requirement                        |
| ------------ | ---------------------------------- |
| QGIS         | 3.22 – 4.99                        |
| Language     | Python 3 (via QGIS bundled Python) |
| UI Framework | PyQt5 (`qgis.PyQt`)                |

## Installation

The plugin has no external Python package manager dependencies. No `requirements.txt` or `pyproject.toml` is required. All core dependencies are provided by QGIS.

### Prerequisites

#### GeoAI Plugin

The companion **GeoAI** plugin is required to run any deep learning tools (SAM and DeepForest).

Ensure that GeoAI is:

1. Installed
2. Enabled in QGIS

GeoAI manages its deep-learning dependencies through a dedicated virtual environment:

```text
~/.qgis_geoai/
```

### Installation Steps

1. **Download**
   Download the GAIA-alpha repository as a ZIP archive from the source repository.

2. **Open QGIS**
   Launch QGIS and navigate to:

   ```text
   Plugins → Manage and Install Plugins...
   ```

3. **Install from ZIP**
   Select **Install from ZIP** from the left-hand sidebar.

4. **Choose File**
   Browse to the downloaded ZIP archive and click **Install Plugin**.

### Manual Installation

You can also manually extract the `kewgis_ai_assistant` directory into your QGIS plugins folder:

```text
~/.local/share/QGIS/QGIS3/profiles/default/python/plugins/
```

## Configuration & Setup

Before using the plugin, configure your API keys:

1. Open the plugin's **Settings** dialog.
2. Select your preferred LLM provider:

   * OpenAI
   * Gemini
   * Claude
3. Enter a valid API key.

> The AI Assistant will not function without a valid API key.

### Optional Settings

* Enable or disable **Simple Mode** to control access to advanced tools such as Python execution.
* Provide API keys for external services, including:

  * Sentinel Hub
  * OpenTopography
  * MapTiler

## Usage

Once installed, enabled, and configured:

### AI Assistant

Access the AI dock panel via:

* The toolbar
* **GAIA → ArcGeek Calculator** menu

Use natural language to interact with your GIS project.

### ArcGeek Calculator

Access the 24 processing algorithms through:

* The **GAIA** menu
* The **QGIS Processing Toolbox**

### GeoAI

Use the GeoAI panels to run deep learning models such as:

* SAM (Segment Anything Model)
* DeepForest

These models can be applied directly to data displayed on your map canvas.

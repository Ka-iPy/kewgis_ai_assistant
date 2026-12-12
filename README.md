<p align="center">
  <img src="assets/hero_banner.png" alt="GAIA-alpha — Your AI-Powered Map Assistant" width="100%">
</p>

<h1 align="center">GAIA-alpha</h1>

<p align="center">
  <strong>Talk to your maps. Let AI do the heavy lifting.</strong>
</p>

<p align="center">
  <a href="https://g-a-i-a.netlify.app/"><img src="https://img.shields.io/badge/website-g--a--i--a.netlify.app-00D4AA?style=for-the-badge&logo=netlify&logoColor=white" alt="Website"></a>&nbsp;
  <a href="https://github.com/Ka-iPy/kewgis_ai_assistant"><img src="https://img.shields.io/badge/GitHub-Source_Code-181717?style=for-the-badge&logo=github&logoColor=white" alt="GitHub"></a>&nbsp;
  <img src="https://img.shields.io/badge/QGIS-3.22_–_4.99-589632?style=for-the-badge&logo=qgis&logoColor=white" alt="QGIS">
  <img src="https://img.shields.io/badge/license-GPL_v2+-blue?style=for-the-badge" alt="License">
</p>

---

## ✨ What is GAIA-alpha?

**GAIA-alpha** is a plugin for [QGIS](https://qgis.org/) that gives you an **AI assistant right inside your mapping software**. Instead of clicking through menus and writing code, you just type what you want in plain English — and the assistant does it for you.

> *"Show me all the rivers within 5km of this city"*
> *"Style this vegetation layer with a green gradient"*
> *"Detect all the trees in the satellite image"*

Whether you're a researcher, urban planner, environmental scientist, or student — GAIA-alpha turns complex GIS tasks into simple conversations.

---

## 🧩 Three Powerful Components

<table>
  <tr>
    <td align="center" width="33%">
      <h3>💬 AI Chat Assistant</h3>
      <p>Ask questions, give instructions, and let the AI interact with your map project for you. It understands your layers, your data, and what you're trying to achieve.</p>
    </td>
    <td align="center" width="33%">
      <h3>🧮 ArcGeek Calculator</h3>
      <p><strong>24 ready-to-use tools</strong> for hydrology, geometry, terrain analysis, land-use change, kriging, flood simulation, and more — no coding required.</p>
    </td>
    <td align="center" width="33%">
      <h3>🧠 GeoAI Deep Learning</h3>
      <p>Run AI models that can <strong>detect trees, segment buildings, identify water bodies</strong>, and more — directly on your map canvas with one click.</p>
    </td>
  </tr>
</table>

---

## 💬 What Can the AI Assistant Do?

The assistant isn't just a chatbot — it can **take real actions** on your GIS project:

| Capability | Examples |
|---|---|
| 🗺️ **Manage your layers** | Create, rename, delete, filter, and join layers |
| 📐 **Run spatial analysis** | Buffer, intersect, calculate distances, clip regions |
| 🎨 **Style & visualize** | Apply color ramps, categorize features, create heatmaps |
| 🌍 **Fetch real-world data** | Download elevation, satellite imagery, weather, and census data |
| 🗂️ **Query OpenStreetMap** | Pull roads, buildings, parks, and points of interest |
| ⚡ **Automate workflows** | Chain multiple operations together in a single request |

---

## 🧮 ArcGeek Calculator — 24 Built-In Tools

No need to search for the right algorithm. These are all accessible from a single menu:

<details>
<summary>📏 <strong>Geometry & Coordinates</strong> — 9 tools</summary>

- Calculate Point Coordinates
- Calculate Line Geometry
- Calculate Polygon Geometry
- Calculate Angles
- Extract Ordered Points from Polygons
- Lines to Ordered Points
- Azimuth and Distance Calculator
- Export to CSV (Excel compatible)
- Tree Planting Pattern Generator

</details>

<details>
<summary>💧 <strong>Hydrology</strong> — 5 tools</summary>

- Stream Network with Order
- Watershed Basin Delineation
- Watershed Morphometric Analysis
- Multiple Basin Delineation by Points
- Global Curve Number

</details>

<details>
<summary>🏔️ <strong>Land & Terrain Analysis</strong> — 7 tools</summary>

- Land Use Change Detection
- Weighted Sum
- Least Cost Path Finder
- Dam Flood Simulation
- Kriging Analysis
- Satellite Index Calculator
- Enhanced Image Classification

</details>

<details>
<summary>🛠️ <strong>Utilities & Visualization</strong> — 3 tools</summary>

- Topographic Profile
- Export Contours to 3D CAD
- Optimized Parcel Division

</details>

---

## 🧠 GeoAI — Deep Learning at Your Fingertips

Run state-of-the-art AI models without writing a single line of code:

| Model | What It Does |
|---|---|
| **Segment Anything (SAM)** | Select and segment any object on your map |
| **DeepForest** | Automatically detect and count trees |
| **Moondream VLM** | Describe what's visible in satellite imagery |
| **Semantic Segmentation** | Classify land cover types across a region |
| **Instance Segmentation** | Identify individual objects (buildings, cars, etc.) |
| **OmniWaterMask** | Detect water in multispectral imagery with red, green, blue and NIR bands |

Use **Plugins → GAIA → GeoAI Setup** to install optional model packages in the bundled manager’s isolated Python environment. Settings reports the interpreter and missing capabilities. Chat package installation targets this environment only. Model weights may require a separate download.

SAM needs a target prompt. Semantic and instance segmentation require matching trained weights and input channels. Water detection needs a band order. Check the reported model when tree detection falls back to SAM. A result with zero detections adds no layer. For imagery services, Gaia renders the requested raster alone at the current canvas extent.

The HLS search checks up to 50 scenes, favors the largest coverage of the requested area and uses lower cloud cover to break ties. It loads one temporary GeoTIFF band, defaulting to red B04. Save temporary results permanently before closing QGIS.

---

## 🤖 Choose Your AI Provider

GAIA-alpha works with the AI service you prefer:

| Provider | Notes |
|---|---|
| **OpenAI** (GPT-4, etc.) | Most widely used |
| **Google Gemini** | Great for large context windows |
| **Anthropic Claude** | Built-in prompt caching saves up to 90% on token costs |
| **Any OpenAI-compatible API** | Use local models, proxies, or Azure OpenAI |

---

## 🚀 Getting Started

### 1. Install the Plugin

Copy the `kewgis_ai_assistant` folder into your QGIS plugins directory:

```
~/.local/share/QGIS/QGIS3/profiles/default/python/plugins/
```

Enable QGIS Processing. Kriging also requires NumPy, SciPy and PyKrige in the QGIS interpreter. The GeoAI environment is separate.

### 2. Enable It in QGIS

Go to **Plugins → Manage and Install Plugins**, find **GAIA-alpha**, and check the box to enable it.

### 3. Set Up Your AI Key

Open the GAIA Settings dialog and enter your API key for your preferred AI provider (OpenAI, Gemini, or Claude).

### 4. Start Chatting!

Open **Plugins → GAIA → GAIA-alpha** and start typing your requests in plain English.

---

## Editing and reviewing results

- Use an exact layer ID when names overlap. Gaia groups edits in an existing edit session and leaves the session open. In-place coordinate and geometry calculations require **OVERWRITE_FIELDS** to replace existing values.
- Ask Gaia to list layers to see which action can be undone. Undo covers tracked additions and styles. Cancelling a workflow leaves earlier completed steps in place. Review the results before retrying.
- Distance and density tools use metres and a projected measurement CRS. Specify a suitable local projection for wide areas. Buffered density uses the area of the buffered zone.
- Simple Mode limits available tools and omits scripting. Review generated code and work on copies of important datasets. Requests go to the configured provider and may include project context, samples and tool results.

## Regression checks

Run these commands from the checkout in a QGIS-enabled Python environment with Processing and pytest available. The interpolation test also needs PyKrige.

```sh
QT_QPA_PLATFORM=offscreen python -m pytest -q tests
```

Run the bundled GeoAI import and menu checks separately with PyQt6 and pytest.

```sh
QT_QPA_PLATFORM=offscreen python -m pytest -q geoai/qgis_plugin/tests
```

The tests use disposable datasets and simulated model and provider responses. They do not download weights or use live API keys.

## 📋 Requirements

| Requirement | Details |
|---|---|
| **QGIS version** | 3.22 – 4.99 |
| **Operating system** | Windows, macOS, Linux |
| **AI API key** | From OpenAI, Google, or Anthropic (free tiers available) |

---

<p align="center">
  <strong>Built with ❤️ for the GIS community</strong><br>
  <a href="https://g-a-i-a.netlify.app/">Website</a> · <a href="https://github.com/Ka-iPy/kewgis_ai_assistant/issues">Report a Bug</a> · <a href="https://github.com/Ka-iPy/kewgis_ai_assistant/">Contribute</a>
</p>

<p align="center">
  <sub>Licensed under GPL v2+</sub>
</p>

"""AI tools for GeoAI deep learning panels.

Registers tools with the shared ``registry`` so the LLM chat assistant
can open GeoAI panels and manage GPU memory via natural language.
"""

from __future__ import annotations

from typing import Any

from .registry import registry

_PANEL_NAMES = {
    "moondream": "Moondream VLM",
    "segmentation": "Semantic Segmentation",
    "instance_segmentation": "Instance Segmentation",
    "samgeo": "Segment Anything",
    "deepforest": "Tree Segmentation",
    "water_segmentation": "Water Segmentation",
}


@registry.register(
    name="geoai_open_panel",
    description=(
        "Open (or toggle) one of the GeoAI deep learning panels embedded in QGIS. "
        "These panels provide GPU-accelerated AI features for geospatial imagery.\n\n"
        "Available panels:\n"
        "  • deepforest: Tree crown detection & forest analysis (DeepForest)\n"
        "  • water_segmentation: Water body detection (OmniWaterMask)\n"
        "  • moondream: Vision-Language model — image captioning, querying, "
        "object detection, and point localization\n"
        "  • samgeo: Segment Anything (SAM, SAM2, SAM3) — interactive segmentation "
        "with text, point, and box prompts\n"
        "  • segmentation: Semantic segmentation — train & run U-Net, DeepLabV3+, "
        "FPN, PSPNet, etc.\n"
        "  • instance_segmentation: Instance segmentation — Mask R-CNN training & "
        "inference\n\n"
        "On first use, a dependency installer will appear to download PyTorch "
        "and other required packages (~2 GB)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "panel": {
                "type": "string",
                "enum": list(_PANEL_NAMES.keys()),
                "description": "Panel key to open.",
            },
        },
        "required": ["panel"],
    },
)
def _tool_open_geoai_panel(iface, args: dict[str, Any]) -> dict[str, Any]:
    panel_key = str(args.get("panel", "")).strip()
    if panel_key not in _PANEL_NAMES:
        available = ", ".join(sorted(_PANEL_NAMES.keys()))
        raise ValueError(
            f"Unknown panel key: {panel_key!r}. Available: {available}"
        )

    # Access the plugin instance to call the toggle method.
    from ..ai_dock import AI_DOCK_INSTANCE

    if AI_DOCK_INSTANCE is None:
        return {"ok": False, "error": "AI dock not initialised."}

    # The plugin instance is stored on the dock's parent hierarchy or
    # we can reach the toggle method via the plugin class.
    # We need to find the KewGISAiAssistantPlugin instance.
    try:
        from qgis.utils import plugins

        plugin = None
        for p in plugins.values():
            if hasattr(p, "_toggle_geoai_dock"):
                plugin = p
                break

        if plugin is None:
            return {
                "ok": False,
                "error": "Could not find KewGIS plugin instance.",
            }

        plugin._toggle_geoai_dock(panel_key)
        return {
            "ok": True,
            "panel": panel_key,
            "message": f"Toggled {_PANEL_NAMES[panel_key]} panel.",
        }

    except Exception as e:
        return {"ok": False, "panel": panel_key, "error": str(e)}


@registry.register(
    name="geoai_clear_gpu",
    description=(
        "Clear GPU memory (CUDA or Apple MPS) and release loaded AI models. "
        "Use when the user wants to free VRAM or encounters GPU out-of-memory errors."
    ),
    parameters={
        "type": "object",
        "properties": {},
    },
)
def _tool_clear_gpu(iface, args: dict[str, Any]) -> dict[str, Any]:
    try:
        from qgis.utils import plugins

        plugin = None
        for p in plugins.values():
            if hasattr(p, "_clear_geoai_gpu_memory"):
                plugin = p
                break

        if plugin is None:
            return {
                "ok": False,
                "error": "Could not find KewGIS plugin instance.",
            }

        plugin._clear_geoai_gpu_memory()
        return {"ok": True, "message": "GPU memory cleared."}

    except Exception as e:
        return {"ok": False, "error": str(e)}

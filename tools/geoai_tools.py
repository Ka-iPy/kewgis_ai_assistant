"""GeoAI tools — pure programmatic wrappers for AI-based geospatial analysis.

NO UI. NO dialogs. NO buttons. Only input -> output.

Dependencies are auto-checked, installed, and retried.
Basemaps are automatically exported to raster before processing.
"""

from __future__ import annotations

import logging
from typing import Any

from .registry import registry

logger = logging.getLogger("geoai_tools")


@registry.register(
    name="geoai_segment",
    description=(
        "Segment features from a raster layer using AI. "
        "Supports SAM/SAM2/SAM3 (interactive segmentation), "
        "semantic segmentation (U-Net, DeepLabV3+), and instance segmentation (Mask R-CNN). "
        "Automatically handles basemap layers by exporting canvas to raster first. "
        "Auto-installs missing dependencies with retry. "
        "Returns a new vector layer with segmented features."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {
                "type": "string",
                "description": "Name of the input layer in QGIS.",
            },
            "model": {
                "type": "string",
                "enum": ["samgeo", "segmentation", "instance_segmentation"],
                "description": "Segmentation model to use. Default: samgeo.",
            },
            "output_name": {
                "type": "string",
                "description": "Optional name for the output layer.",
            },
        },
        "required": ["layer_name"],
    },
)
def _tool_geoai_segment(iface, args: dict[str, Any]) -> dict[str, Any]:
    from ..geoai_core import geoai_segment_layer

    logger.info(f"[GeoAI Tool] geoai_segment called: {args}")

    layer_name = str(args["layer_name"]).strip()
    model = str(args.get("model", "samgeo")).strip()
    output_name = args.get("output_name")

    result = geoai_segment_layer(layer_name, model=model, output_name=output_name)

    logger.info(f"[GeoAI Tool] geoai_segment result: {result.get('status', 'unknown')}")
    return result


@registry.register(
    name="geoai_detect_trees",
    description=(
        "Detect tree crowns in a raster layer using the DeepForest model. "
        "Automatically handles basemap layers by exporting canvas to raster first. "
        "If DeepForest is unavailable, automatically falls back to SAM segmentation. "
        "Auto-installs missing dependencies with retry. "
        "Returns a vector layer with tree locations as points."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {
                "type": "string",
                "description": "Name of the input raster layer.",
            },
            "output_name": {
                "type": "string",
                "description": "Optional name for the output layer.",
            },
        },
        "required": ["layer_name"],
    },
)
def _tool_geoai_detect_trees(iface, args: dict[str, Any]) -> dict[str, Any]:
    from ..geoai_core import detect_trees_pipeline

    logger.info(f"[GeoAI Tool] geoai_detect_trees called: {args}")

    layer_name = str(args["layer_name"]).strip()
    output_name = args.get("output_name")

    result = detect_trees_pipeline(layer_name, output_name=output_name)

    logger.info(
        f"[GeoAI Tool] geoai_detect_trees result: {result.get('status', 'unknown')}"
    )
    return result


@registry.register(
    name="geoai_detect_water",
    description=(
        "Detect water bodies in a raster layer using OmniWaterMask. "
        "Automatically handles basemap layers by exporting canvas to raster first. "
        "Auto-installs missing dependencies with retry. "
        "Returns a vector layer with water body polygons."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {
                "type": "string",
                "description": "Name of the input raster layer.",
            },
            "output_name": {
                "type": "string",
                "description": "Optional name for the output layer.",
            },
        },
        "required": ["layer_name"],
    },
)
def _tool_geoai_detect_water(iface, args: dict[str, Any]) -> dict[str, Any]:
    from ..geoai_core import geoai_detect_water as _detect

    logger.info(f"[GeoAI Tool] geoai_detect_water called: {args}")

    layer_name = str(args["layer_name"]).strip()
    output_name = args.get("output_name")

    result = _detect(layer_name, output_name=output_name)

    logger.info(
        f"[GeoAI Tool] geoai_detect_water result: {result.get('status', 'unknown')}"
    )
    return result


@registry.register(
    name="geoai_vlm_query",
    description=(
        "Query a raster layer using the Moondream Vision-Language Model (VLM). "
        "Ask questions about the image content, describe features, or detect objects. "
        "Automatically handles basemap layers by exporting canvas to raster first. "
        "Returns a text response describing what the model sees."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {
                "type": "string",
                "description": "Name of the raster layer to analyze.",
            },
            "prompt": {
                "type": "string",
                "description": "Text prompt or question about the image.",
            },
        },
        "required": ["layer_name", "prompt"],
    },
)
def _tool_geoai_vlm_query(iface, args: dict[str, Any]) -> dict[str, Any]:
    from ..geoai_core import geoai_vlm_query as _query

    logger.info(f"[GeoAI Tool] geoai_vlm_query called: layer={args.get('layer_name')}")

    layer_name = str(args["layer_name"]).strip()
    prompt = str(args["prompt"]).strip()

    result = _query(layer_name, prompt)

    logger.info(
        f"[GeoAI Tool] geoai_vlm_query result: {result.get('status', 'unknown')}"
    )
    return result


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
def _tool_geoai_clear_gpu(iface, args: dict[str, Any]) -> dict[str, Any]:
    from ..geoai_core import geoai_clear_gpu as _clear

    logger.info("[GeoAI Tool] geoai_clear_gpu called")

    result = _clear()

    logger.info(
        f"[GeoAI Tool] geoai_clear_gpu result: {result.get('status', 'unknown')}"
    )
    return result

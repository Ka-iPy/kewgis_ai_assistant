"""Schemas and dispatch for the bundled, subprocess-based GeoAI runners."""

from .registry import registry

_LAYER = {"type": "string", "description": "Raster name or exact project layer ID."}
_PROMPT = {"type": "string", "description": "Target object or question about the raster."}
_COMMON = {"layer_name": _LAYER, "output_name": {"type": "string"}}


def _run(iface, args, model):
    from ..geoai_core import run_model

    return run_model(iface, model=model, **args)


@registry.register(
    name="geoai_segment",
    description=(
        "Create a polygon layer from a georeferenced raster. SAM requires a target prompt. "
        "Semantic or instance inference requires an existing trained model_path and matching channels."
    ),
    parameters={
        "type": "object",
        "properties": {
            **_COMMON,
            "model": {"type": "string", "enum": ["samgeo", "segmentation", "instance_segmentation"]},
            "prompt": _PROMPT,
            "model_path": {"type": "string"},
            "backend": {"type": "string", "enum": ["transformers", "meta"]},
            "num_channels": {"type": "integer", "minimum": 1},
            "num_classes": {"type": "integer", "minimum": 1},
            "architecture": {"type": "string"},
            "encoder_name": {"type": "string"},
            "confidence_threshold": {"type": "number", "minimum": 0, "maximum": 1},
        },
        "required": ["layer_name"],
    },
)
def _tool_geoai_segment(iface, args):
    options = dict(args)
    model = options.pop("model", "samgeo")
    if model not in ("samgeo", "segmentation", "instance_segmentation"):
        raise ValueError("Invalid segmentation model")
    return _run(iface, options, model)


@registry.register(
    name="geoai_detect_trees",
    description="Detect tree crown polygons with DeepForest. Falls back to SAM when only SAM is installed.",
    parameters={
        "type": "object",
        "properties": {
            **_COMMON,
            "score_threshold": {"type": "number", "minimum": 0, "maximum": 1},
        },
        "required": ["layer_name"],
    },
)
def _tool_geoai_detect_trees(iface, args):
    return _run(iface, args, "deepforest")


@registry.register(
    name="geoai_detect_water",
    description="Create water polygons from a multispectral raster with red, green, blue and NIR.",
    parameters={
        "type": "object",
        "properties": {
            **_COMMON,
            "band_order": {
                "type": ["string", "array"],
                "items": {"type": "integer"},
                "description": "naip, sentinel2, landsat, or four one-based band numbers in RGB-NIR order.",
            },
        },
        "required": ["layer_name", "band_order"],
    },
)
def _tool_geoai_detect_water(iface, args):
    return _run(iface, args, "water_segmentation")


@registry.register(
    name="geoai_vlm_query",
    description="Ask Moondream a question about a raster and return its answer.",
    parameters={
        "type": "object",
        "properties": {"layer_name": _LAYER, "prompt": _PROMPT},
        "required": ["layer_name", "prompt"],
    },
)
def _tool_geoai_vlm_query(iface, args):
    return _run(iface, args, "moondream")


@registry.register(
    name="geoai_clear_gpu",
    description="Release persistent model clients owned by Gaia panels.",
    parameters={"type": "object", "properties": {}},
)
def _tool_geoai_clear_gpu(iface, args):
    from ..geoai_core import geoai_clear_gpu

    return geoai_clear_gpu()

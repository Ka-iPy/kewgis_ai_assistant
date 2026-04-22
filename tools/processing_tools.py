"""Processing algorithm wrappers — clip, dissolve, merge, reproject, select/extract by location, raster ops."""

from __future__ import annotations

from typing import Any

from qgis.core import QgsProject

from .helpers import refresh_canvas, require_layer, require_vector_layer
from .registry import registry


# ── qgis_clip ────────────────────────────────────────────────────────


@registry.register(
    name="qgis_clip",
    description="Clip a vector layer using another vector layer as a mask (native:clip).",
    parameters={
        "type": "object",
        "properties": {
            "input_layer": {"type": "string", "description": "Name of the layer to clip."},
            "overlay_layer": {"type": "string", "description": "Name of the mask/clip layer."},
            "output_name": {"type": "string", "description": "Name for the output layer."},
        },
        "required": ["input_layer", "overlay_layer"],
    },
)
def _tool_clip(iface, args: dict[str, Any]) -> dict[str, Any]:
    import processing

    inp = require_vector_layer(args["input_layer"])
    overlay = require_vector_layer(args["overlay_layer"])
    output_name = str(args.get("output_name", "clipped"))

    result = processing.run(
        "native:clip",
        {
            "INPUT": inp,
            "OVERLAY": overlay,
            "OUTPUT": "memory:" + output_name,
        },
    )

    out = result["OUTPUT"]
    out.setName(output_name)
    QgsProject.instance().addMapLayer(out)
    refresh_canvas(iface)

    return {"ok": True, "layer_name": output_name, "features": out.featureCount()}


# ── qgis_dissolve ────────────────────────────────────────────────────


@registry.register(
    name="qgis_dissolve",
    description="Dissolve features in a vector layer, optionally by one or more fields (native:dissolve).",
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "field": {
                "type": ["string", "array"],
                "items": {"type": "string"},
                "description": "Field name(s) to dissolve by. Omit to dissolve all.",
            },
            "output_name": {"type": "string"},
        },
        "required": ["layer_name"],
    },
)
def _tool_dissolve(iface, args: dict[str, Any]) -> dict[str, Any]:
    import processing

    layer = require_vector_layer(args["layer_name"])
    output_name = str(args.get("output_name", "dissolved"))

    field = args.get("field", [])
    if isinstance(field, str):
        field = [field]

    result = processing.run(
        "native:dissolve",
        {
            "INPUT": layer,
            "FIELD": field,
            "OUTPUT": "memory:" + output_name,
        },
    )

    out = result["OUTPUT"]
    out.setName(output_name)
    QgsProject.instance().addMapLayer(out)
    refresh_canvas(iface)

    return {"ok": True, "layer_name": output_name, "features": out.featureCount()}


# ── qgis_merge_layers ────────────────────────────────────────────────


@registry.register(
    name="qgis_merge_layers",
    description="Merge multiple vector layers into a single layer (native:mergevectorlayers).",
    parameters={
        "type": "object",
        "properties": {
            "layer_names": {
                "type": "array",
                "items": {"type": "string"},
                "description": "List of layer names to merge.",
            },
            "output_name": {"type": "string"},
        },
        "required": ["layer_names"],
    },
)
def _tool_merge_layers(iface, args: dict[str, Any]) -> dict[str, Any]:
    import processing

    names = args.get("layer_names", [])
    if not names or len(names) < 2:
        raise ValueError("At least two layer names are required.")

    layers = [require_vector_layer(n) for n in names]
    output_name = str(args.get("output_name", "merged"))

    result = processing.run(
        "native:mergevectorlayers",
        {
            "LAYERS": layers,
            "CRS": layers[0].crs(),
            "OUTPUT": "memory:" + output_name,
        },
    )

    out = result["OUTPUT"]
    out.setName(output_name)
    QgsProject.instance().addMapLayer(out)
    refresh_canvas(iface)

    return {"ok": True, "layer_name": output_name, "features": out.featureCount()}


# ── qgis_reproject_layer ─────────────────────────────────────────────


@registry.register(
    name="qgis_reproject_layer",
    description="Reproject a vector layer to a different CRS (native:reprojectlayer).",
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "target_crs": {
                "type": "string",
                "description": "Target CRS authority ID, e.g. 'EPSG:4326'.",
            },
            "output_name": {"type": "string"},
        },
        "required": ["layer_name", "target_crs"],
    },
)
def _tool_reproject_layer(iface, args: dict[str, Any]) -> dict[str, Any]:
    import processing

    layer = require_vector_layer(args["layer_name"])
    target_crs = str(args["target_crs"])
    output_name = str(args.get("output_name", f"{layer.name()}_{target_crs.replace(':', '_')}"))

    result = processing.run(
        "native:reprojectlayer",
        {
            "INPUT": layer,
            "TARGET_CRS": target_crs,
            "OUTPUT": "memory:" + output_name,
        },
    )

    out = result["OUTPUT"]
    out.setName(output_name)
    QgsProject.instance().addMapLayer(out)
    refresh_canvas(iface)

    return {"ok": True, "layer_name": output_name, "crs": target_crs, "features": out.featureCount()}


# ── qgis_select_by_location ──────────────────────────────────────────


@registry.register(
    name="qgis_select_by_location",
    description=(
        "Select features in a layer based on their spatial relationship to features in another layer. "
        "Predicates: 0=intersects, 1=contains, 2=disjoint, 3=equals, 4=touches, 5=within, "
        "6=overlaps, 7=crosses. Method: 0=new selection, 1=add, 2=select within, 3=remove."
    ),
    parameters={
        "type": "object",
        "properties": {
            "input_layer": {"type": "string", "description": "Layer to select features from."},
            "intersect_layer": {"type": "string", "description": "Layer to compare against."},
            "predicate": {
                "type": ["integer", "array"],
                "items": {"type": "integer"},
                "description": "Spatial predicate(s). Default: 0 (intersects).",
            },
            "method": {
                "type": "integer",
                "description": "Selection method. Default: 0 (new selection).",
            },
        },
        "required": ["input_layer", "intersect_layer"],
    },
)
def _tool_select_by_location(iface, args: dict[str, Any]) -> dict[str, Any]:
    import processing

    inp = require_vector_layer(args["input_layer"])
    intersect = require_vector_layer(args["intersect_layer"])

    predicate = args.get("predicate", [0])
    if isinstance(predicate, int):
        predicate = [predicate]
    method = int(args.get("method", 0))

    processing.run(
        "native:selectbylocation",
        {
            "INPUT": inp,
            "INTERSECT": intersect,
            "PREDICATE": predicate,
            "METHOD": method,
        },
    )

    refresh_canvas(iface)

    return {
        "ok": True,
        "layer_name": inp.name(),
        "selected": inp.selectedFeatureCount(),
    }


# ── qgis_clip_raster ─────────────────────────────────────────────────


@registry.register(
    name="qgis_clip_raster",
    description="Clip a raster layer using a vector mask layer (gdal:cliprasterbymasklayer).",
    parameters={
        "type": "object",
        "properties": {
            "raster_layer": {"type": "string", "description": "Name of the raster layer to clip."},
            "mask_layer": {"type": "string", "description": "Name of the vector mask layer."},
            "output_name": {"type": "string"},
            "crop_to_cutline": {
                "type": "boolean",
                "description": "Crop extent to the mask geometry. Default: true.",
            },
        },
        "required": ["raster_layer", "mask_layer"],
    },
)
def _tool_clip_raster(iface, args: dict[str, Any]) -> dict[str, Any]:
    import processing
    import tempfile
    import os

    raster = require_layer(args["raster_layer"])
    mask = require_vector_layer(args["mask_layer"])
    output_name = str(args.get("output_name", "clipped_raster"))
    crop = args.get("crop_to_cutline", True)

    out_path = os.path.join(tempfile.gettempdir(), f"{output_name}.tif")

    processing.run(
        "gdal:cliprasterbymasklayer",
        {
            "INPUT": raster,
            "MASK": mask,
            "CROP_TO_CUTLINE": crop,
            "OUTPUT": out_path,
        },
    )

    from qgis.core import QgsRasterLayer

    out_layer = QgsRasterLayer(out_path, output_name)
    if not out_layer.isValid():
        raise ValueError(f"Failed to load clipped raster from {out_path}")

    QgsProject.instance().addMapLayer(out_layer)
    refresh_canvas(iface)

    return {"ok": True, "layer_name": output_name, "path": out_path}


# ── qgis_warp_raster ─────────────────────────────────────────────────


@registry.register(
    name="qgis_warp_raster",
    description="Reproject (warp) a raster layer to a different CRS (gdal:warpreproject).",
    parameters={
        "type": "object",
        "properties": {
            "raster_layer": {"type": "string"},
            "target_crs": {
                "type": "string",
                "description": "Target CRS authority ID, e.g. 'EPSG:3857'.",
            },
            "output_name": {"type": "string"},
        },
        "required": ["raster_layer", "target_crs"],
    },
)
def _tool_warp_raster(iface, args: dict[str, Any]) -> dict[str, Any]:
    import processing
    import tempfile
    import os

    raster = require_layer(args["raster_layer"])
    target_crs = str(args["target_crs"])
    output_name = str(args.get("output_name", "warped_raster"))

    out_path = os.path.join(tempfile.gettempdir(), f"{output_name}.tif")

    processing.run(
        "gdal:warpreproject",
        {
            "INPUT": raster,
            "TARGET_CRS": target_crs,
            "OUTPUT": out_path,
        },
    )

    from qgis.core import QgsRasterLayer

    out_layer = QgsRasterLayer(out_path, output_name)
    if not out_layer.isValid():
        raise ValueError(f"Failed to load warped raster from {out_path}")

    QgsProject.instance().addMapLayer(out_layer)
    refresh_canvas(iface)

    return {"ok": True, "layer_name": output_name, "crs": target_crs, "path": out_path}


# ── qgis_raster_calculator ───────────────────────────────────────────


@registry.register(
    name="qgis_raster_calculator",
    description=(
        "Evaluate a raster-algebra expression across raster layers using the QGIS raster calculator. "
        "Reference bands as \"layer_name@band_number\", e.g. '\"DEM@1\" * 2'."
    ),
    parameters={
        "type": "object",
        "properties": {
            "expression": {
                "type": "string",
                "description": "Raster calculator expression, e.g. '\"DEM@1\" - \"DEM_old@1\"'.",
            },
            "layers": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Names of the raster layers referenced in the expression.",
            },
            "output_name": {"type": "string"},
        },
        "required": ["expression", "layers"],
    },
)
def _tool_raster_calculator(iface, args: dict[str, Any]) -> dict[str, Any]:
    import processing
    import tempfile
    import os

    expression = str(args["expression"])
    layer_names = args.get("layers", [])
    output_name = str(args.get("output_name", "raster_calc_result"))

    raster_layers = [require_layer(n) for n in layer_names]

    ref = raster_layers[0] if raster_layers else None
    if ref is None:
        raise ValueError("At least one raster layer must be specified.")

    out_path = os.path.join(tempfile.gettempdir(), f"{output_name}.tif")

    processing.run(
        "qgis:rastercalculator",
        {
            "EXPRESSION": expression,
            "LAYERS": raster_layers,
            "OUTPUT": out_path,
        },
    )

    from qgis.core import QgsRasterLayer

    out_layer = QgsRasterLayer(out_path, output_name)
    if not out_layer.isValid():
        raise ValueError(f"Failed to load raster calculator result from {out_path}")

    QgsProject.instance().addMapLayer(out_layer)
    refresh_canvas(iface)

    return {"ok": True, "layer_name": output_name, "path": out_path}

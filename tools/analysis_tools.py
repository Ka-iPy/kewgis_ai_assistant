"""Spatial analysis AI tools — select, buffer, intersect, join, stats, expressions."""

from __future__ import annotations

from typing import Any

from qgis.core import (
    QgsField,
    QgsProject,
    QgsVectorLayer,
)

from .helpers import QVARIANT, refresh_canvas, require_vector_layer
from .registry import registry
from .processing_outputs import publish_vector, processing_result, resolve_inputs
from .run_context import run_processing, is_cancel_requested
from .spatial import MEASUREMENT_CRS, distance_field, measurement_crs, transformer, index_layer, nearest
from ..vector_edits import calculate_field, matching_ids


# ── qgis_select_by_distance ──────────────────────────────────────────


@registry.register(
    name="qgis_select_by_distance",
    description="Select features in a layer that are within a certain distance from features in a target layer.",
    parameters={
        "type": "object",
        "properties": {
            "measurement_crs": MEASUREMENT_CRS,
            "layer_name": {"type": "string"},
            "target_layer": {"type": "string"},
            "distance": {"type": "number", "description": "Distance in metres."},
        },
        "required": ["layer_name", "target_layer", "distance"],
    },
)
def _tool_select_by_distance(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = require_vector_layer(args["layer_name"])
    target = require_vector_layer(args["target_layer"])
    distance = float(args["distance"])
    if distance < 0:
        raise ValueError("Distance must be nonnegative")
    crs = measurement_crs(layer, args)
    index = index_layer(target, crs)
    project = transformer(layer, crs)
    selected = [feature.id() for feature in layer.getFeatures()
                if nearest(index, project(feature)) <= distance]
    layer.selectByIds(selected)
    refresh_canvas(iface)
    return {"ok": True, "selected": len(selected), "measurement_crs": crs.authid(), "units": "m"}


# ── qgis_buffer_layer ────────────────────────────────────────────────


@registry.register(
    name="qgis_buffer_layer",
    description="Create a buffer around features in a layer.",
    parameters={
        "type": "object",
        "properties": {
            "measurement_crs": MEASUREMENT_CRS,
            "layer_name": {"type": "string"},
            "distance": {"type": "number", "description": "Distance in metres."},
            "output_name": {"type": "string"},
        },
        "required": ["layer_name", "distance"],
    },
)
def _tool_buffer_layer(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = require_vector_layer(args["layer_name"])
    crs = measurement_crs(layer, args)
    def reproject(source, target):
        return run_processing("native:reprojectlayer", {
            "INPUT": source, "TARGET_CRS": target, "OUTPUT": "memory:"
        })["OUTPUT"]
    source = reproject(layer, crs) if layer.crs() != crs else layer
    out = run_processing("native:buffer", {
        "INPUT": source, "DISTANCE": float(args["distance"]), "SEGMENTS": 8,
        "DISSOLVE": False, "OUTPUT": "memory:"
    })["OUTPUT"]
    if layer.crs() != crs:
        out = reproject(out, layer.crs())
    result = publish_vector(iface, out, str(args.get("output_name", "buffer")))
    return dict(result, measurement_crs=crs.authid(), units="m")


# ── qgis_intersection ────────────────────────────────────────────────


@registry.register(
    name="qgis_intersection",
    description="Create an intersection of two layers.",
    parameters={
        "type": "object",
        "properties": {
            "layer_a": {"type": "string"},
            "layer_b": {"type": "string"},
            "output_name": {"type": "string"},
        },
        "required": ["layer_a", "layer_b"],
    },
)
def _tool_intersection(iface, args: dict[str, Any]) -> dict[str, Any]:
    a = require_vector_layer(args["layer_a"])
    b = require_vector_layer(args["layer_b"])
    if not a.crs().isValid() or not b.crs().isValid():
        raise ValueError("Both layers need a valid CRS")
    out = run_processing("native:intersection", {
        "INPUT": a, "OVERLAY": b, "OVERLAY_FIELDS_PREFIX": "overlay_", "OUTPUT": "memory:"
    })["OUTPUT"]
    return publish_vector(iface, out, str(args.get("output_name", "intersection")))


# ── qgis_add_field_and_calculate ─────────────────────────────────────


@registry.register(
    name="qgis_add_field_and_calculate",
    description=(
        "Add a new field to a vector layer and populate it using a QGIS expression. "
        "The expression is evaluated per feature using the proper QGIS expression engine. "
        "Examples: '$area', '$length', '\"population\" / $area', "
        "'concat(\"name\", \" district\")'."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "field_name": {"type": "string", "description": "Name of the new field."},
            "field_type": {
                "type": "string",
                "enum": ["string", "integer", "double"],
                "description": "Data type for the new field (default: double).",
            },
            "expression": {
                "type": "string",
                "description": "QGIS expression to evaluate per feature.",
            },
        },
        "required": ["layer_name", "field_name", "expression"],
    },
)
def _tool_add_field_and_calculate(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = require_vector_layer(args["layer_name"])
    name = str(args["field_name"])
    kind = str(args.get("field_type", "double")).lower()
    if kind not in QVARIANT:
        raise ValueError("Unsupported field type")
    count = calculate_field(layer, QgsField(name, QVARIANT[kind]), str(args["expression"]),
                            is_cancel_requested)
    refresh_canvas(iface)
    return {"ok": True, "field_name": name, "field_type": kind,
            "features_updated": count, "eval_errors": 0}


# ── qgis_nearest_join ────────────────────────────────────────────────


@registry.register(
    name="qgis_nearest_join",
    description="Join distance to the nearest feature from a target layer.",
    parameters={
        "type": "object",
        "properties": {
            "measurement_crs": MEASUREMENT_CRS,
            "source_layer": {"type": "string"},
            "target_layer": {"type": "string"},
            "field_name": {"type": "string"},
        },
        "required": ["source_layer", "target_layer"],
    },
)
def _tool_nearest_join(iface, args: dict[str, Any]) -> dict[str, Any]:
    field = str(args.get("field_name", "nearest_dist"))
    result = distance_field(iface, args, args["source_layer"], args["target_layer"], field)
    return dict(result, field_name=field)


# ── qgis_safe_nearest_join ───────────────────────────────────────────


@registry.register(
    name="qgis_safe_nearest_join",
    description="Join distance to the nearest feature from a target layer, safe version.",
    parameters={
        "type": "object",
        "properties": {
            "measurement_crs": MEASUREMENT_CRS,
            "source_layer": {"type": "string"},
            "target_layer": {"type": "string"},
            "field_name": {"type": "string"},
        },
        "required": ["source_layer", "target_layer"],
    },
)
def _tool_safe_nearest_join(iface, args: dict[str, Any]) -> dict[str, Any]:
    field = str(args.get("field_name", "nearest_dist"))
    result = distance_field(iface, args, args["source_layer"], args["target_layer"], field)
    return dict(result, field_name=field)


# ── qgis_extract_by_expression ────────────────────────────────────────


@registry.register(
    name="qgis_extract_by_expression",
    description="Extract features matching an expression into a new memory layer.",
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "expression": {"type": "string"},
            "output_name": {"type": "string"},
        },
        "required": ["layer_name", "expression"],
    },
)
def _tool_extract_by_expression(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = require_vector_layer(args["layer_name"])
    output_name = str(args.get("output_name", "extracted")).strip()
    result = run_processing("native:extractbyexpression", {
        "INPUT": layer, "EXPRESSION": str(args["expression"]), "OUTPUT": "memory:",
    })
    output = publish_vector(iface, result.get("OUTPUT"), output_name)
    return dict(output, count=output["features"])


# ── qgis_run_processing ──────────────────────────────────────────────


@registry.register(
    name="qgis_run_processing",
    description="Run a native QGIS processing algorithm.",
    parameters={
        "type": "object",
        "properties": {
            "algorithm_id": {"type": "string"},
            "params": {"type": "object"},
        },
        "required": ["algorithm_id", "params"],
    },
)
def _tool_run_processing(iface, args: dict[str, Any]) -> dict[str, Any]:
    from qgis.core import QgsApplication

    algorithm_id = str(args.get("algorithm_id", ""))
    algorithm = QgsApplication.processingRegistry().algorithmById(algorithm_id)
    if algorithm is None:
        raise ValueError(f"Unknown processing algorithm {algorithm_id!r}")
    params = resolve_inputs(algorithm, args.get("params", {}))
    return processing_result(iface, run_processing(algorithm_id, params))


# ── qgis_layer_stats ─────────────────────────────────────────────────


@registry.register(
    name="qgis_layer_stats",
    description="Get minimum, maximum, and average stats for a numeric field in a layer.",
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "field_name": {"type": "string"},
        },
        "required": ["layer_name", "field_name"],
    },
)
def _tool_layer_stats(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = require_vector_layer(args["layer_name"])
    field_name = str(args["field_name"])

    values = []
    for f in layer.getFeatures():
        val = f.attribute(field_name)
        if val is not None:
            try:
                values.append(float(val))
            except (ValueError, TypeError):
                pass

    if not values:
        raise ValueError(f"No numeric values in field: {field_name}")

    return {
        "ok": True,
        "layer_name": layer.name(),
        "field_name": field_name,
        "min": min(values),
        "max": max(values),
        "avg": sum(values) / len(values),
        "count": len(values),
    }


# ── qgis_select_by_expression ────────────────────────────────────────


@registry.register(
    name="qgis_select_by_expression",
    description="Select features in a layer using a QGIS expression filter.",
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "expression": {"type": "string"},
        },
        "required": ["layer_name", "expression"],
    },
)
def _tool_select_by_expression(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = require_vector_layer(args["layer_name"])
    selected = list(matching_ids(layer, str(args["expression"]), is_cancel_requested))
    layer.selectByIds(selected)
    refresh_canvas(iface)

    return {
        "ok": True,
        "layer_name": layer.name(),
        "selected": layer.selectedFeatureCount(),
    }


# ── qgis_get_selected_features ───────────────────────────────────────


@registry.register(
    name="qgis_get_selected_features",
    description=(
        "Return the attributes (and optionally WKT geometry) of the currently "
        "selected features in a vector layer."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "include_geometry": {
                "type": "boolean",
                "description": "If true, include WKT geometry for each feature. Default: false.",
            },
        },
        "required": ["layer_name"],
    },
)
def _tool_get_selected_features(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = require_vector_layer(args["layer_name"])
    include_geom = bool(args.get("include_geometry", False))

    selected = layer.selectedFeatures()
    if not selected:
        return {"ok": True, "layer_name": layer.name(), "features": [], "count": 0}

    field_names = [f.name() for f in layer.fields()]
    features = []
    for feat in selected:
        entry: dict[str, Any] = {"fid": feat.id()}
        for fn in field_names:
            v = feat.attribute(fn)
            entry[fn] = str(v)[:200] if v is not None else None
        if include_geom and feat.hasGeometry():
            entry["wkt"] = feat.geometry().asWkt()[:2000]
        features.append(entry)

    return {
        "ok": True,
        "layer_name": layer.name(),
        "features": features,
        "count": len(features),
    }


# ── qgis_clear_selection ─────────────────────────────────────────────


@registry.register(
    name="qgis_clear_selection",
    description=(
        "Clear the selection on a specific layer, or on ALL layers if no "
        "layer_name is provided."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {
                "type": "string",
                "description": "Layer name. Omit to clear selection on all layers.",
            },
        },
    },
)
def _tool_clear_selection(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer_name = str(args.get("layer_name", "")).strip()

    if layer_name:
        layer = require_vector_layer(layer_name)
        layer.removeSelection()
        refresh_canvas(iface)
        return {"ok": True, "layer_name": layer.name()}

    # Clear all layers
    project = QgsProject.instance()
    cleared = 0
    for lyr in project.mapLayers().values():
        if isinstance(lyr, QgsVectorLayer) and lyr.selectedFeatureCount() > 0:
            lyr.removeSelection()
            cleared += 1
    refresh_canvas(iface)
    return {"ok": True, "layers_cleared": cleared}


# ── qgis_geometry_info ────────────────────────────────────────────────


@registry.register(
    name="qgis_geometry_info",
    description=(
        "Get geometry measurements (area, perimeter/length, centroid) for features "
        "in a vector layer. Returns aggregate stats and per-feature details (up to limit). "
        "Uses the layer's CRS units."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "limit": {
                "type": "integer",
                "description": "Max features to return details for (default 20).",
            },
            "selected_only": {
                "type": "boolean",
                "description": "If true, only compute for selected features. Default: false.",
            },
        },
        "required": ["layer_name"],
    },
)
def _tool_geometry_info(iface, args: dict[str, Any]) -> dict[str, Any]:
    from qgis.core import QgsDistanceArea, QgsWkbTypes

    layer = require_vector_layer(args["layer_name"])
    limit = int(args.get("limit", 20))
    selected_only = bool(args.get("selected_only", False))

    da = QgsDistanceArea()
    da.setSourceCrs(layer.crs(), QgsProject.instance().transformContext())
    if not layer.crs().isValid() or not da.setEllipsoid(layer.crs().ellipsoidAcronym()):
        raise ValueError("Layer needs a valid measurement ellipsoid")

    is_polygon = layer.geometryType() == QgsWkbTypes.PolygonGeometry
    is_line = layer.geometryType() == QgsWkbTypes.LineGeometry

    feats = layer.selectedFeatures() if selected_only else layer.getFeatures()
    details = []
    total_area = 0.0
    total_length = 0.0

    for i, feat in enumerate(feats):
        if not feat.hasGeometry():
            continue
        geom = feat.geometry()

        entry: dict[str, Any] = {"fid": feat.id()}
        centroid = geom.centroid().asPoint()
        entry["centroid_x"] = round(centroid.x(), 6)
        entry["centroid_y"] = round(centroid.y(), 6)

        if is_polygon:
            area = da.measureArea(geom)
            perim = da.measurePerimeter(geom)
            entry["area"] = round(area, 4)
            entry["perimeter"] = round(perim, 4)
            total_area += area
            total_length += perim
        elif is_line:
            length = da.measureLength(geom)
            entry["length"] = round(length, 4)
            total_length += length

        if i < limit:
            details.append(entry)

    result: dict[str, Any] = {
        "ok": True,
        "layer_name": layer.name(),
        "crs": layer.crs().authid(),
        "feature_count": len(details),
        "length_units": "m", "area_units": "m²",
        "features": details,
    }

    if is_polygon:
        result["total_area"] = round(total_area, 4)
        result["total_perimeter"] = round(total_length, 4)
    elif is_line:
        result["total_length"] = round(total_length, 4)

    return result

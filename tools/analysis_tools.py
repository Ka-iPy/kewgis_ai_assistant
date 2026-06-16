"""Spatial analysis AI tools — select, buffer, intersect, join, stats, expressions."""

from __future__ import annotations

from typing import Any

from qgis.core import (
    QgsFeature,
    QgsField,
    QgsProject,
    QgsSpatialIndex,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QVariant

from .helpers import QVARIANT, refresh_canvas, require_vector_layer
from .registry import registry


# ── qgis_select_by_distance ──────────────────────────────────────────


@registry.register(
    name="qgis_select_by_distance",
    description="Select features in a layer that are within a certain distance from features in a target layer.",
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "target_layer": {"type": "string"},
            "distance": {"type": "number"},
        },
        "required": ["layer_name", "target_layer", "distance"],
    },
)
def _tool_select_by_distance(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = require_vector_layer(args["layer_name"])
    target = require_vector_layer(args["target_layer"])
    distance = float(args.get("distance", 50.0))

    index = QgsSpatialIndex(target.getFeatures())
    target_by_id = {f.id(): f for f in target.getFeatures()}

    selected_ids = []
    for feat in layer.getFeatures():
        geom = feat.geometry()
        search_rect = geom.boundingBox()
        search_rect.grow(distance)
        candidate_ids = index.intersects(search_rect)
        for nid in candidate_ids:
            target_feat = target_by_id.get(nid)
            if (
                target_feat is not None
                and target_feat.isValid()
                and geom.distance(target_feat.geometry()) <= distance
            ):
                selected_ids.append(feat.id())
                break

    layer.selectByIds(selected_ids)
    refresh_canvas(iface)

    return {"ok": True, "selected": len(selected_ids)}


# ── qgis_buffer_layer ────────────────────────────────────────────────


@registry.register(
    name="qgis_buffer_layer",
    description="Create a buffer around features in a layer.",
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "distance": {"type": "number"},
            "output_name": {"type": "string"},
        },
        "required": ["layer_name", "distance"],
    },
)
def _tool_buffer_layer(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = require_vector_layer(args["layer_name"])
    distance = float(args.get("distance", 10.0))
    output_name = str(args.get("output_name", "buffer"))

    buffer_layer = QgsVectorLayer(
        "Polygon?crs=" + layer.crs().authid(), output_name, "memory"
    )
    prov = buffer_layer.dataProvider()
    prov.addAttributes(list(layer.fields()))
    buffer_layer.updateFields()

    feats = []
    for f in layer.getFeatures():
        new_feat = QgsFeature(f)
        new_feat.setGeometry(f.geometry().buffer(distance, 8))
        feats.append(new_feat)

    prov.addFeatures(feats)
    QgsProject.instance().addMapLayer(buffer_layer)
    refresh_canvas(iface)

    return {"ok": True, "layer_name": output_name}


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
    la = require_vector_layer(args["layer_a"])
    lb = require_vector_layer(args["layer_b"])
    output_name = str(args.get("output_name", "intersection"))

    out_layer = QgsVectorLayer(
        "Polygon?crs=" + la.crs().authid(), output_name, "memory"
    )
    prov = out_layer.dataProvider()

    feats = []
    for fa in la.getFeatures():
        for fb in lb.getFeatures():
            if fa.geometry().intersects(fb.geometry()):
                geom = fa.geometry().intersection(fb.geometry())
                if not geom.isEmpty() and not geom.isNull():
                    f = QgsFeature(fa)
                    f.setGeometry(geom)
                    feats.append(f)

    prov.addFeatures(feats)
    QgsProject.instance().addMapLayer(out_layer)
    refresh_canvas(iface)

    return {"ok": True, "layer_name": output_name, "features": len(feats)}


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
    from qgis.core import (
        QgsExpression,
        QgsExpressionContext,
        QgsExpressionContextUtils,
    )

    layer = require_vector_layer(args["layer_name"])
    field_name = str(args["field_name"])
    expression_str = str(args["expression"])
    ftype_str = str(args.get("field_type", "double")).lower()
    ftype = QVARIANT.get(ftype_str, QVariant.Double)

    expr = QgsExpression(expression_str)
    if expr.hasParserError():
        raise ValueError(f"Invalid QGIS expression: {expr.parserErrorString()}")

    if not layer.startEditing():
        raise ValueError("Could not start editing layer")

    layer.dataProvider().addAttributes([QgsField(field_name, ftype)])
    layer.updateFields()
    idx = layer.fields().indexFromName(field_name)
    if idx < 0:
        layer.rollBack()
        raise ValueError(f"Field '{field_name}' could not be created")

    ctx = QgsExpressionContext()
    ctx.appendScopes(QgsExpressionContextUtils.layerScopes(layer))

    errors = 0
    for feat in layer.getFeatures():
        ctx.setFeature(feat)
        value = expr.evaluate(ctx)
        if expr.hasEvalError():
            value = None
            errors += 1
        layer.changeAttributeValue(feat.id(), idx, value)

    if not layer.commitChanges():
        err = layer.commitError() or "commitChanges failed"
        layer.rollBack()
        raise ValueError(err)

    layer.triggerRepaint()
    refresh_canvas(iface)

    return {
        "ok": True,
        "field_name": field_name,
        "field_type": ftype_str,
        "features_updated": layer.featureCount(),
        "eval_errors": errors,
    }


# ── qgis_nearest_join ────────────────────────────────────────────────


@registry.register(
    name="qgis_nearest_join",
    description="Join distance to the nearest feature from a target layer.",
    parameters={
        "type": "object",
        "properties": {
            "source_layer": {"type": "string"},
            "target_layer": {"type": "string"},
            "field_name": {"type": "string"},
        },
        "required": ["source_layer", "target_layer"],
    },
)
def _tool_nearest_join(iface, args: dict[str, Any]) -> dict[str, Any]:
    src = require_vector_layer(args["source_layer"])
    tgt = require_vector_layer(args["target_layer"])
    field_name = str(args.get("field_name", "nearest_dist"))

    index = QgsSpatialIndex(tgt.getFeatures())

    if not src.startEditing():
        raise ValueError("Could not start editing source layer")

    src.dataProvider().addAttributes([QgsField(field_name, QVariant.Double)])
    src.updateFields()
    idx = src.fields().indexFromName(field_name)

    for f in src.getFeatures():
        pt = f.geometry().asPoint()
        if pt:
            nearest_id = index.nearestNeighbor(pt, 1)[0]
            nearest_feat = tgt.getFeature(nearest_id)
            if nearest_feat.isValid():
                dist = f.geometry().distance(nearest_feat.geometry())
                src.changeAttributeValue(f.id(), idx, dist)

    src.commitChanges()
    src.triggerRepaint()
    refresh_canvas(iface)

    return {"ok": True, "field_name": field_name}


# ── qgis_safe_nearest_join ───────────────────────────────────────────


@registry.register(
    name="qgis_safe_nearest_join",
    description="Join distance to the nearest feature from a target layer, safe version.",
    parameters={
        "type": "object",
        "properties": {
            "source_layer": {"type": "string"},
            "target_layer": {"type": "string"},
            "field_name": {"type": "string"},
        },
        "required": ["source_layer", "target_layer"],
    },
)
def _tool_safe_nearest_join(iface, args: dict[str, Any]) -> dict[str, Any]:
    src = require_vector_layer(args["source_layer"])
    tgt = require_vector_layer(args["target_layer"])
    field_name = str(args.get("field_name", "nearest_dist"))

    index = QgsSpatialIndex(tgt.getFeatures())

    if not src.startEditing():
        raise ValueError("Could not start editing source layer")

    src.dataProvider().addAttributes([QgsField(field_name, QVariant.Double)])
    src.updateFields()
    idx = src.fields().indexFromName(field_name)

    for f in src.getFeatures():
        geom = f.geometry()
        if geom.type() != 0:
            geom = geom.centroid()

        pt = geom.asPoint()
        if pt:
            nearest_id = index.nearestNeighbor(pt, 1)[0]
            nearest_feat = tgt.getFeature(nearest_id)
            if nearest_feat.isValid():
                dist = f.geometry().distance(nearest_feat.geometry())
                src.changeAttributeValue(f.id(), idx, dist)

    src.commitChanges()
    src.triggerRepaint()
    refresh_canvas(iface)

    return {"ok": True, "field_name": field_name}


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
    import re
    from qgis.core import QgsMessageLog, Qgis

    from .run_context import run_processing

    layer = require_vector_layer(args["layer_name"])
    output_name = str(args.get("output_name", "extracted")).strip()
    
    # Sanitize output name for memory provider
    output_name = re.sub(r"[^a-zA-Z0-0_]", "_", output_name)

    try:
        result = run_processing(
            "native:extractbyexpression",
            {
                "INPUT": layer,
                "EXPRESSION": str(args["expression"]),
                "OUTPUT": "memory:" + output_name,
            },
        )
        
        out_layer = result["OUTPUT"]
        if out_layer is None:
            raise ValueError("Processing returned no output layer.")
            
        out_layer.setName(output_name)
        QgsProject.instance().addMapLayer(out_layer)
        refresh_canvas(iface)

        return {"ok": True, "layer_name": output_name, "count": out_layer.featureCount()}
    except Exception as e:
        QgsMessageLog.logMessage(f"Extraction failed: {str(e)}", "GAIA", Qgis.MessageLevel.Critical)
        return {"ok": False, "error": f"Could not extract features: {str(e)}"}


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
    from .run_context import run_processing

    algorithm_id = str(args.get("algorithm_id", ""))
    if not algorithm_id:
        raise ValueError("algorithm_id is required")

    result = run_processing(algorithm_id, args.get("params", {}))
    refresh_canvas(iface)
    return {"ok": True, "result": str(result)[:500]}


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
    layer.selectByExpression(str(args["expression"]))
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
    da.setEllipsoid(QgsProject.instance().ellipsoid())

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
        "features": details,
    }

    if is_polygon:
        result["total_area"] = round(total_area, 4)
        result["total_perimeter"] = round(total_length, 4)
    elif is_line:
        result["total_length"] = round(total_length, 4)

    return result

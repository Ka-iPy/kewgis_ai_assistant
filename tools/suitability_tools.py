"""Suitability analysis AI tools — extracted from PyLUSATQ algorithms.

Self-contained implementations using QGIS native processing, expressions,
and NumPy.  No pylusat dependency required.
"""

from __future__ import annotations

from typing import Any

import processing  # type: ignore
from qgis.core import (
    QgsExpression,
    QgsExpressionContext,
    QgsExpressionContextUtils,
    QgsField,
    QgsProject,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QVariant

from .helpers import refresh_canvas, require_vector_layer
from .registry import registry


# =====================================================================
# 1. qgis_weighted_sum
# =====================================================================


@registry.register(
    name="qgis_weighted_sum",
    description=(
        "Calculate a weighted sum over multiple numeric fields in a vector layer. "
        "Commonly used to combine suitability criteria into a single score. "
        "The number of fields must equal the number of weights."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {
                "type": "string",
                "description": "Name of the input vector layer.",
            },
            "fields": {
                "type": "array",
                "items": {"type": "string"},
                "description": "List of numeric field names to combine.",
            },
            "weights": {
                "type": "array",
                "items": {"type": "number"},
                "description": "Weights for each field (same order/length as fields).",
            },
            "output_field": {
                "type": "string",
                "description": "Name of the new field to store the weighted sum.",
            },
        },
        "required": ["layer_name", "fields", "weights", "output_field"],
    },
)
def _tool_weighted_sum(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = require_vector_layer(args["layer_name"])
    fields = list(args["fields"])
    weights = [float(w) for w in args["weights"]]
    output_field = str(args["output_field"])

    if len(fields) != len(weights):
        raise ValueError(
            f"Number of fields ({len(fields)}) does not match "
            f"number of weights ({len(weights)})."
        )

    # Build expression: "field1" * w1 + "field2" * w2 + ...
    parts = [f'"{f}" * {w}' for f, w in zip(fields, weights)]
    expression_str = " + ".join(parts)

    expr = QgsExpression(expression_str)
    if expr.hasParserError():
        raise ValueError(f"Invalid expression: {expr.parserErrorString()}")

    if not layer.startEditing():
        raise ValueError("Could not start editing layer")

    layer.dataProvider().addAttributes([QgsField(output_field, QVariant.Double)])
    layer.updateFields()
    idx = layer.fields().indexFromName(output_field)
    if idx < 0:
        layer.rollBack()
        raise ValueError(f"Field '{output_field}' could not be created")

    ctx = QgsExpressionContext()
    ctx.appendScopes(QgsExpressionContextUtils.layerScopes(layer))

    for feat in layer.getFeatures():
        ctx.setFeature(feat)
        value = expr.evaluate(ctx)
        if expr.hasEvalError():
            value = None
        layer.changeAttributeValue(feat.id(), idx, value)

    if not layer.commitChanges():
        layer.rollBack()
        raise ValueError(layer.commitError() or "commitChanges failed")

    layer.triggerRepaint()
    refresh_canvas(iface)

    return {
        "ok": True,
        "layer_name": layer.name(),
        "output_field": output_field,
        "expression": expression_str,
        "features_updated": layer.featureCount(),
    }


# =====================================================================
# 2. qgis_linear_rescale
# =====================================================================


@registry.register(
    name="qgis_linear_rescale",
    description=(
        "Rescale values in a numeric field to a new range (default 1–9). "
        "Used to normalise suitability criteria onto a common scale. "
        "If start < end the direction is preserved; if start > end it is reversed."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "input_field": {
                "type": "string",
                "description": "Numeric field to rescale.",
            },
            "output_field": {
                "type": "string",
                "description": "Name for the rescaled field.",
            },
            "start": {
                "type": "number",
                "description": "Start of input range (omit to use field min).",
            },
            "end": {
                "type": "number",
                "description": "End of input range (omit to use field max).",
            },
            "new_min": {
                "type": "number",
                "description": "Minimum of output range (default 1).",
            },
            "new_max": {
                "type": "number",
                "description": "Maximum of output range (default 9).",
            },
        },
        "required": ["layer_name", "input_field", "output_field"],
    },
)
def _tool_linear_rescale(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = require_vector_layer(args["layer_name"])
    input_field = str(args["input_field"])
    output_field = str(args["output_field"])
    new_min = float(args.get("new_min", 1))
    new_max = float(args.get("new_max", 9))

    # Gather field values to compute defaults for start/end
    values = []
    for f in layer.getFeatures():
        val = f.attribute(input_field)
        if val is not None:
            try:
                values.append(float(val))
            except (ValueError, TypeError):
                pass
    if not values:
        raise ValueError(f"No numeric values in field '{input_field}'")

    start = float(args.get("start", min(values)))
    end = float(args.get("end", max(values)))

    if start == end:
        raise ValueError("Start and end values are identical — cannot rescale")

    # Linear rescale expression
    # output = new_min + (value - start) * (new_max - new_min) / (end - start)
    # Clamp to [new_min, new_max]
    scale_factor = (new_max - new_min) / (end - start)
    expr_str = (
        f'max({new_min}, min({new_max}, '
        f'{new_min} + ("{input_field}" - {start}) * {scale_factor}))'
    )

    expr = QgsExpression(expr_str)
    if expr.hasParserError():
        raise ValueError(f"Invalid expression: {expr.parserErrorString()}")

    if not layer.startEditing():
        raise ValueError("Could not start editing layer")

    layer.dataProvider().addAttributes([QgsField(output_field, QVariant.Double)])
    layer.updateFields()
    idx = layer.fields().indexFromName(output_field)
    if idx < 0:
        layer.rollBack()
        raise ValueError(f"Field '{output_field}' could not be created")

    ctx = QgsExpressionContext()
    ctx.appendScopes(QgsExpressionContextUtils.layerScopes(layer))

    for feat in layer.getFeatures():
        ctx.setFeature(feat)
        value = expr.evaluate(ctx)
        if expr.hasEvalError():
            value = None
        layer.changeAttributeValue(feat.id(), idx, value)

    if not layer.commitChanges():
        layer.rollBack()
        raise ValueError(layer.commitError() or "commitChanges failed")

    layer.triggerRepaint()
    refresh_canvas(iface)

    return {
        "ok": True,
        "layer_name": layer.name(),
        "output_field": output_field,
        "range_in": [start, end],
        "range_out": [new_min, new_max],
    }


# =====================================================================
# 3. qgis_reclassify_field
# =====================================================================


@registry.register(
    name="qgis_reclassify_field",
    description=(
        "Reclassify a field by mapping values or ranges to new values. "
        "Specify rules as a list of dicts with 'min', 'max', 'value' keys "
        "for ranges, or 'old', 'value' for exact matches. "
        "Example ranges: [{\"min\": 0, \"max\": 100, \"value\": 1}, {\"min\": 100, \"max\": 500, \"value\": 5}]. "
        "Example exact: [{\"old\": \"residential\", \"value\": 9}, {\"old\": \"industrial\", \"value\": 3}]."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "input_field": {"type": "string", "description": "Field to reclassify."},
            "output_field": {"type": "string", "description": "New field name."},
            "rules": {
                "type": "array",
                "items": {"type": "object"},
                "description": (
                    "List of reclassification rules. "
                    "Range rules: {min, max, value}. Exact rules: {old, value}."
                ),
            },
            "nodata_value": {
                "type": "number",
                "description": "Value for features not matching any rule (default 0).",
            },
        },
        "required": ["layer_name", "input_field", "output_field", "rules"],
    },
)
def _tool_reclassify_field(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = require_vector_layer(args["layer_name"])
    input_field = str(args["input_field"])
    output_field = str(args["output_field"])
    rules = list(args["rules"])
    nodata = args.get("nodata_value", 0)

    # Build CASE WHEN expression
    clauses = []
    for rule in rules:
        if "min" in rule and "max" in rule:
            clauses.append(
                f'WHEN "{input_field}" >= {rule["min"]} AND '
                f'"{input_field}" < {rule["max"]} THEN {rule["value"]}'
            )
        elif "old" in rule:
            old_val = rule["old"]
            if isinstance(old_val, str):
                clauses.append(
                    f"WHEN \"{input_field}\" = '{old_val}' THEN {rule['value']}"
                )
            else:
                clauses.append(
                    f'WHEN "{input_field}" = {old_val} THEN {rule["value"]}'
                )

    if not clauses:
        raise ValueError("No valid reclassification rules provided.")

    expr_str = "CASE " + " ".join(clauses) + f" ELSE {nodata} END"

    expr = QgsExpression(expr_str)
    if expr.hasParserError():
        raise ValueError(f"Invalid expression: {expr.parserErrorString()}")

    if not layer.startEditing():
        raise ValueError("Could not start editing layer")

    layer.dataProvider().addAttributes([QgsField(output_field, QVariant.Double)])
    layer.updateFields()
    idx = layer.fields().indexFromName(output_field)
    if idx < 0:
        layer.rollBack()
        raise ValueError(f"Field '{output_field}' could not be created")

    ctx = QgsExpressionContext()
    ctx.appendScopes(QgsExpressionContextUtils.layerScopes(layer))

    for feat in layer.getFeatures():
        ctx.setFeature(feat)
        value = expr.evaluate(ctx)
        if expr.hasEvalError():
            value = nodata
        layer.changeAttributeValue(feat.id(), idx, value)

    if not layer.commitChanges():
        layer.rollBack()
        raise ValueError(layer.commitError() or "commitChanges failed")

    layer.triggerRepaint()
    refresh_canvas(iface)

    return {
        "ok": True,
        "layer_name": layer.name(),
        "output_field": output_field,
        "rules_applied": len(clauses),
    }


# =====================================================================
# 4. qgis_point_distance
# =====================================================================


@registry.register(
    name="qgis_point_distance",
    description=(
        "Calculate distance from each feature in the input layer to the nearest "
        "point in a point layer. Adds a distance field to the input layer. "
        "Used for proximity-based suitability criteria."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string", "description": "Input vector layer."},
            "point_layer": {"type": "string", "description": "Point layer to measure distance to."},
            "output_field": {
                "type": "string",
                "description": "Name for the distance field (default: 'pt_dist').",
            },
        },
        "required": ["layer_name", "point_layer"],
    },
)
def _tool_point_distance(iface, args: dict[str, Any]) -> dict[str, Any]:
    from qgis.core import QgsSpatialIndex

    layer = require_vector_layer(args["layer_name"])
    point_layer = require_vector_layer(args["point_layer"])
    output_field = str(args.get("output_field", "pt_dist"))

    index = QgsSpatialIndex(point_layer.getFeatures())
    pt_feats = {f.id(): f for f in point_layer.getFeatures()}

    if not layer.startEditing():
        raise ValueError("Could not start editing layer")

    layer.dataProvider().addAttributes([QgsField(output_field, QVariant.Double)])
    layer.updateFields()
    idx = layer.fields().indexFromName(output_field)

    for feat in layer.getFeatures():
        geom = feat.geometry()
        centroid = geom.centroid() if geom.type() != 0 else geom
        pt = centroid.asPoint()
        nearest_ids = index.nearestNeighbor(pt, 1)
        if nearest_ids:
            nf = pt_feats.get(nearest_ids[0])
            if nf and nf.isValid():
                dist = geom.distance(nf.geometry())
                layer.changeAttributeValue(feat.id(), idx, dist)

    if not layer.commitChanges():
        layer.rollBack()
        raise ValueError(layer.commitError() or "commitChanges failed")

    layer.triggerRepaint()
    refresh_canvas(iface)

    return {"ok": True, "layer_name": layer.name(), "output_field": output_field}


# =====================================================================
# 5. qgis_line_distance
# =====================================================================


@registry.register(
    name="qgis_line_distance",
    description=(
        "Calculate distance from each feature in the input layer to the nearest "
        "line feature. Adds a distance field. "
        "Used for proximity criteria (e.g., distance to roads, rivers)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string", "description": "Input vector layer."},
            "line_layer": {"type": "string", "description": "Line layer to measure distance to."},
            "output_field": {
                "type": "string",
                "description": "Name for the distance field (default: 'ln_dist').",
            },
        },
        "required": ["layer_name", "line_layer"],
    },
)
def _tool_line_distance(iface, args: dict[str, Any]) -> dict[str, Any]:
    from qgis.core import QgsSpatialIndex

    layer = require_vector_layer(args["layer_name"])
    line_layer = require_vector_layer(args["line_layer"])
    output_field = str(args.get("output_field", "ln_dist"))

    index = QgsSpatialIndex(line_layer.getFeatures())
    ln_feats = {f.id(): f for f in line_layer.getFeatures()}

    if not layer.startEditing():
        raise ValueError("Could not start editing layer")

    layer.dataProvider().addAttributes([QgsField(output_field, QVariant.Double)])
    layer.updateFields()
    idx = layer.fields().indexFromName(output_field)

    for feat in layer.getFeatures():
        geom = feat.geometry()
        centroid = geom.centroid() if geom.type() != 0 else geom
        pt = centroid.asPoint()
        # Check more neighbours for lines — geometry is elongated
        nearest_ids = index.nearestNeighbor(pt, 5)
        min_dist = float("inf")
        for nid in nearest_ids:
            nf = ln_feats.get(nid)
            if nf and nf.isValid():
                d = geom.distance(nf.geometry())
                if d < min_dist:
                    min_dist = d
        if min_dist < float("inf"):
            layer.changeAttributeValue(feat.id(), idx, min_dist)

    if not layer.commitChanges():
        layer.rollBack()
        raise ValueError(layer.commitError() or "commitChanges failed")

    layer.triggerRepaint()
    refresh_canvas(iface)

    return {"ok": True, "layer_name": layer.name(), "output_field": output_field}


# =====================================================================
# 6. qgis_point_density
# =====================================================================


@registry.register(
    name="qgis_point_density",
    description=(
        "Calculate the density of point features within a search radius of each "
        "polygon in the input layer. Adds a density field (count / area). "
        "Used for measuring concentration of amenities, facilities, etc."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string", "description": "Input polygon layer."},
            "point_layer": {"type": "string", "description": "Point layer to calculate density of."},
            "output_field": {
                "type": "string",
                "description": "Name for the density field (default: 'pt_den').",
            },
            "search_radius": {
                "type": "number",
                "description": "Buffer radius around polygons (0 = polygon area only). In layer CRS units.",
            },
        },
        "required": ["layer_name", "point_layer"],
    },
)
def _tool_point_density(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = require_vector_layer(args["layer_name"])
    point_layer = require_vector_layer(args["point_layer"])
    output_field = str(args.get("output_field", "pt_den"))
    search_radius = float(args.get("search_radius", 0))

    # If search_radius > 0, buffer the input layer first
    if search_radius > 0:
        buf_result = processing.run(
            "native:buffer",
            {
                "INPUT": layer,
                "DISTANCE": search_radius,
                "SEGMENTS": 8,
                "DISSOLVE": False,
                "OUTPUT": "memory:buffered_zones",
            },
        )
        zone_layer = buf_result["OUTPUT"]
    else:
        zone_layer = layer

    # Count points in each polygon
    result = processing.run(
        "native:countpointsinpolygon",
        {
            "POLYGONS": zone_layer,
            "POINTS": point_layer,
            "FIELD": "_pt_count_",
            "OUTPUT": "memory:counted",
        },
    )
    counted = result["OUTPUT"]

    # Now compute density = count / area and write to original layer
    if not layer.startEditing():
        raise ValueError("Could not start editing layer")

    layer.dataProvider().addAttributes([QgsField(output_field, QVariant.Double)])
    layer.updateFields()
    idx = layer.fields().indexFromName(output_field)

    count_idx = counted.fields().indexFromName("_pt_count_")
    count_map = {}
    for feat in counted.getFeatures():
        count_map[feat.id()] = feat.attribute(count_idx) or 0

    for feat in layer.getFeatures():
        count = count_map.get(feat.id(), 0)
        area = feat.geometry().area()
        density = count / area if area > 0 else 0
        layer.changeAttributeValue(feat.id(), idx, density)

    if not layer.commitChanges():
        layer.rollBack()
        raise ValueError(layer.commitError() or "commitChanges failed")

    layer.triggerRepaint()
    refresh_canvas(iface)

    return {"ok": True, "layer_name": layer.name(), "output_field": output_field}


# =====================================================================
# 7. qgis_line_density
# =====================================================================


@registry.register(
    name="qgis_line_density",
    description=(
        "Calculate the density of line features within each polygon of the input "
        "layer (total line length / polygon area). "
        "Used for road density, river network density, etc."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string", "description": "Input polygon layer."},
            "line_layer": {"type": "string", "description": "Line layer."},
            "output_field": {
                "type": "string",
                "description": "Name for the density field (default: 'ln_den').",
            },
            "search_radius": {
                "type": "number",
                "description": "Buffer around polygons (0 = polygon only). CRS units.",
            },
        },
        "required": ["layer_name", "line_layer"],
    },
)
def _tool_line_density(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = require_vector_layer(args["layer_name"])
    line_layer = require_vector_layer(args["line_layer"])
    output_field = str(args.get("output_field", "ln_den"))
    search_radius = float(args.get("search_radius", 0))

    if search_radius > 0:
        buf_result = processing.run(
            "native:buffer",
            {
                "INPUT": layer,
                "DISTANCE": search_radius,
                "SEGMENTS": 8,
                "DISSOLVE": False,
                "OUTPUT": "memory:buffered_zones",
            },
        )
        zone_layer = buf_result["OUTPUT"]
    else:
        zone_layer = layer

    # Sum line lengths within each polygon
    result = processing.run(
        "native:sumlinelengths",
        {
            "POLYGONS": zone_layer,
            "LINES": line_layer,
            "LEN_FIELD": "_ln_len_",
            "COUNT_FIELD": "_ln_cnt_",
            "OUTPUT": "memory:summed",
        },
    )
    summed = result["OUTPUT"]

    if not layer.startEditing():
        raise ValueError("Could not start editing layer")

    layer.dataProvider().addAttributes([QgsField(output_field, QVariant.Double)])
    layer.updateFields()
    idx = layer.fields().indexFromName(output_field)

    len_idx = summed.fields().indexFromName("_ln_len_")
    len_map = {}
    for feat in summed.getFeatures():
        len_map[feat.id()] = feat.attribute(len_idx) or 0.0

    for feat in layer.getFeatures():
        total_len = len_map.get(feat.id(), 0.0)
        area = feat.geometry().area()
        density = total_len / area if area > 0 else 0
        layer.changeAttributeValue(feat.id(), idx, density)

    if not layer.commitChanges():
        layer.rollBack()
        raise ValueError(layer.commitError() or "commitChanges failed")

    layer.triggerRepaint()
    refresh_canvas(iface)

    return {"ok": True, "layer_name": layer.name(), "output_field": output_field}


# =====================================================================
# 8. qgis_idw_interpolation
# =====================================================================


@registry.register(
    name="qgis_idw_interpolation",
    description=(
        "Perform Inverse Distance Weighting (IDW) interpolation from a point layer "
        "onto input features. Used to estimate continuous surfaces from sample "
        "points (e.g., soil quality, pollution levels)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {
                "type": "string",
                "description": "Input layer that receives interpolated values.",
            },
            "interpolate_layer": {
                "type": "string",
                "description": "Point layer containing sample values.",
            },
            "interpolate_field": {
                "type": "string",
                "description": "Numeric field in interpolate_layer with values to interpolate.",
            },
            "output_field": {
                "type": "string",
                "description": "Name for the interpolated field (default: 'idw_val').",
            },
            "power": {
                "type": "number",
                "description": "Power parameter (default 2). Higher = less distant influence.",
            },
            "n_neighbors": {
                "type": "integer",
                "description": "Number of nearest neighbors to use (default 12).",
            },
        },
        "required": ["layer_name", "interpolate_layer", "interpolate_field"],
    },
)
def _tool_idw_interpolation(iface, args: dict[str, Any]) -> dict[str, Any]:
    import numpy as np
    from qgis.core import QgsSpatialIndex

    layer = require_vector_layer(args["layer_name"])
    interp_layer = require_vector_layer(args["interpolate_layer"])
    interp_field = str(args["interpolate_field"])
    output_field = str(args.get("output_field", "idw_val"))
    power = float(args.get("power", 2.0))
    n_neighbors = int(args.get("n_neighbors", 12))

    # Build spatial index and value lookup for interpolation layer
    index = QgsSpatialIndex(interp_layer.getFeatures())
    field_idx = interp_layer.fields().indexFromName(interp_field)
    if field_idx < 0:
        raise ValueError(f"Field '{interp_field}' not found in '{interp_layer.name()}'")

    interp_data = {}  # fid -> (geometry, value)
    for f in interp_layer.getFeatures():
        val = f.attribute(field_idx)
        if val is not None:
            try:
                interp_data[f.id()] = (f.geometry(), float(val))
            except (ValueError, TypeError):
                pass

    if not interp_data:
        raise ValueError(f"No valid numeric values in field '{interp_field}'")

    if not layer.startEditing():
        raise ValueError("Could not start editing layer")

    layer.dataProvider().addAttributes([QgsField(output_field, QVariant.Double)])
    layer.updateFields()
    idx = layer.fields().indexFromName(output_field)

    for feat in layer.getFeatures():
        geom = feat.geometry()
        centroid = geom.centroid()
        pt = centroid.asPoint()

        nearest_ids = index.nearestNeighbor(pt, n_neighbors)

        weights_arr = []
        values_arr = []
        for nid in nearest_ids:
            data = interp_data.get(nid)
            if data is None:
                continue
            n_geom, n_val = data
            dist = geom.distance(n_geom)
            if dist == 0:
                # Exact location match — use value directly
                weights_arr = [1.0]
                values_arr = [n_val]
                break
            w = 1.0 / (dist ** power)
            weights_arr.append(w)
            values_arr.append(n_val)

        if weights_arr:
            w_arr = np.array(weights_arr)
            v_arr = np.array(values_arr)
            idw_value = float(np.sum(w_arr * v_arr) / np.sum(w_arr))
            layer.changeAttributeValue(feat.id(), idx, idw_value)

    if not layer.commitChanges():
        layer.rollBack()
        raise ValueError(layer.commitError() or "commitChanges failed")

    layer.triggerRepaint()
    refresh_canvas(iface)

    return {"ok": True, "layer_name": layer.name(), "output_field": output_field}


# =====================================================================
# 9. qgis_suitability_select
# =====================================================================


@registry.register(
    name="qgis_suitability_select",
    description=(
        "Select features from the input layer based on spatial relationship with "
        "another layer. Outputs a new layer with matching features. "
        "Predicates: intersects, contains, within, crosses, overlaps, touches."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string", "description": "Input layer to select from."},
            "select_layer": {"type": "string", "description": "Selection layer."},
            "predicate": {
                "type": "string",
                "enum": ["intersects", "contains", "within", "crosses", "overlaps", "touches"],
                "description": "Spatial predicate (default 'intersects').",
            },
            "output_name": {"type": "string", "description": "Name for the output layer."},
        },
        "required": ["layer_name", "select_layer"],
    },
)
def _tool_suitability_select(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = require_vector_layer(args["layer_name"])
    select_layer = require_vector_layer(args["select_layer"])
    predicate = str(args.get("predicate", "intersects")).lower()
    output_name = str(args.get("output_name", "selected"))

    # Map predicate names to native:extractbylocation codes
    pred_map = {
        "intersects": 0,
        "contains": 1,
        "disjoint": 2,
        "equals": 3,
        "touches": 4,
        "overlaps": 5,
        "within": 6,
        "crosses": 7,
    }
    pred_code = pred_map.get(predicate, 0)

    result = processing.run(
        "native:extractbylocation",
        {
            "INPUT": layer,
            "INTERSECT": select_layer,
            "PREDICATE": [pred_code],
            "OUTPUT": "memory:" + output_name,
        },
    )

    out_layer = result["OUTPUT"]
    out_layer.setName(output_name)
    QgsProject.instance().addMapLayer(out_layer)
    refresh_canvas(iface)

    return {
        "ok": True,
        "layer_name": output_name,
        "count": out_layer.featureCount(),
        "predicate": predicate,
    }


# =====================================================================
# 10. qgis_erase
# =====================================================================


@registry.register(
    name="qgis_erase",
    description=(
        "Erase (remove) the parts of the input layer that overlap with the "
        "erase layer. Outputs a new layer with the remaining geometry. "
        "Used to exclude unsuitable areas (e.g., remove flood zones)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string", "description": "Input layer."},
            "erase_layer": {"type": "string", "description": "Layer defining areas to erase."},
            "output_name": {"type": "string", "description": "Name for the output layer."},
        },
        "required": ["layer_name", "erase_layer"],
    },
)
def _tool_erase(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = require_vector_layer(args["layer_name"])
    erase_layer = require_vector_layer(args["erase_layer"])
    output_name = str(args.get("output_name", "erased"))

    result = processing.run(
        "native:difference",
        {
            "INPUT": layer,
            "OVERLAY": erase_layer,
            "OUTPUT": "memory:" + output_name,
        },
    )

    out_layer = result["OUTPUT"]
    out_layer.setName(output_name)
    QgsProject.instance().addMapLayer(out_layer)
    refresh_canvas(iface)

    return {
        "ok": True,
        "layer_name": output_name,
        "features": out_layer.featureCount(),
    }

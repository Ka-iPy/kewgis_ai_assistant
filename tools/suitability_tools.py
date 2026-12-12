"""Suitability analysis AI tools — extracted from PyLUSATQ algorithms.

Self-contained implementations using QGIS native processing, expressions,
and NumPy.  No pylusat dependency required.
"""

from __future__ import annotations

from typing import Any

from qgis.core import (
    QgsExpression,
    QgsField,
    QgsProject,
)
from qgis.PyQt.QtCore import QVariant

from .helpers import refresh_canvas, require_vector_layer
from .registry import registry
from .processing_outputs import publish_vector
from .spatial import predicate_code, MEASUREMENT_CRS, distance_field, measurement_crs, density, index_layer, write_metric
from .run_context import is_cancel_requested, run_processing
from ..vector_edits import calculate_field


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
    parts = [f"{QgsExpression.quotedColumnRef(f)} * {w}" for f, w in zip(fields, weights)]
    expression_str = " + ".join(parts)

    calculate_field(layer, QgsField(output_field, QVariant.Double), expression_str, is_cancel_requested)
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

    calculate_field(layer, QgsField(output_field, QVariant.Double), expr_str, is_cancel_requested)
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

    field = QgsExpression.quotedColumnRef(input_field)
    clauses = []
    for rule in rules:
        if "min" in rule and "max" in rule:
            test = f"{field} >= {float(rule['min'])} AND {field} < {float(rule['max'])}"
        elif "old" in rule:
            test = f"{field} = {QgsExpression.quotedValue(rule['old'])}"
        else:
            raise ValueError("Each rule needs either min/max or old")
        clauses.append(f"WHEN {test} THEN {float(rule['value'])}")

    if not clauses:
        raise ValueError("No valid reclassification rules provided.")

    expr_str = "CASE " + " ".join(clauses) + f" ELSE {nodata} END"

    calculate_field(layer, QgsField(output_field, QVariant.Double), expr_str, is_cancel_requested)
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
            "measurement_crs": MEASUREMENT_CRS,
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
    return distance_field(iface, args, args["layer_name"], args["point_layer"],
                          args.get("output_field", "pt_dist"))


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
            "measurement_crs": MEASUREMENT_CRS,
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
    return distance_field(iface, args, args["layer_name"], args["line_layer"],
                          args.get("output_field", "ln_dist"))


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
            "measurement_crs": MEASUREMENT_CRS,
            "layer_name": {"type": "string", "description": "Input polygon layer."},
            "point_layer": {"type": "string", "description": "Point layer to calculate density of."},
            "output_field": {
                "type": "string",
                "description": "Name for the density field (default: 'pt_den').",
            },
            "search_radius": {
                "type": "number",
                "description": "Buffer radius around polygons (0 = polygon area only). In metres. Density uses the buffered area in m².",
            },
        },
        "required": ["layer_name", "point_layer"],
    },
)
def _tool_point_density(iface, args: dict[str, Any]) -> dict[str, Any]:
    return density(iface, args, lines=False)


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
            "measurement_crs": MEASUREMENT_CRS,
            "layer_name": {"type": "string", "description": "Input polygon layer."},
            "line_layer": {"type": "string", "description": "Line layer."},
            "output_field": {
                "type": "string",
                "description": "Name for the density field (default: 'ln_den').",
            },
            "search_radius": {
                "type": "number",
                "description": "Buffer around polygons (0 = polygon only). Metres. Density uses the buffered area in m².",
            },
        },
        "required": ["layer_name", "line_layer"],
    },
)
def _tool_line_density(iface, args: dict[str, Any]) -> dict[str, Any]:
    return density(iface, args, lines=True)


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
            "measurement_crs": MEASUREMENT_CRS,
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
    import math
    layer = require_vector_layer(args["layer_name"])
    samples = require_vector_layer(args["interpolate_layer"])
    field = args["interpolate_field"]
    if samples.fields().indexFromName(field) < 0:
        raise ValueError(f"Unknown interpolation field {field}")
    power = float(args.get("power", 2))
    neighbors = int(args.get("n_neighbors", 12))
    if not math.isfinite(power) or power <= 0 or neighbors <= 0:
        raise ValueError("power and n_neighbors must be positive")
    crs = measurement_crs(layer, args)
    values = {}
    for feature in samples.getFeatures():
        try:
            value = float(feature[field])
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            values[feature.id()] = value
    index = index_layer(samples, crs, values)

    def interpolate(geom):
        center = geom.centroid()
        pairs = [(center.distance(index.geometry(i)), values[i])
                 for i in index.nearestNeighbor(center, neighbors)]
        if not pairs:
            raise ValueError("No interpolation samples")
        exact = [v for d, v in pairs if d == 0]
        if exact:
            return sum(exact) / len(exact)
        scale = min(d for d, _ in pairs)
        weights = [(scale / d) ** power for d, _ in pairs]
        return sum(w * v for w, (_, v) in zip(weights, pairs)) / sum(weights)

    return write_metric(iface, layer, crs, args.get("output_field", "idw_val"), interpolate, field)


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

    pred_code = predicate_code(predicate)

    result = run_processing(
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

    result = run_processing(
        "native:difference",
        {
            "INPUT": layer,
            "OVERLAY": erase_layer,
            "OUTPUT": "memory:" + output_name,
        },
    )

    return publish_vector(iface, result.get("OUTPUT"), output_name)

"""Styling AI tools — color by expression, rule-based styles, proximity highlighting."""

from __future__ import annotations

from typing import Any

from qgis.core import (
    QgsRuleBasedRenderer,
    QgsSymbol,
)
from qgis.PyQt.QtGui import QColor

from .helpers import refresh_canvas, require_vector_layer, apply_renderer, apply_renderers
from ..vector_edits import matching_ids, prepare_expression
from .run_context import is_cancel_requested
from .registry import registry
from .spatial import MEASUREMENT_CRS, measurement_crs, transformer, index_layer


# ── qgis_highlight_features_by_proximity ─────────────────────────────


@registry.register(
    name="qgis_highlight_features_by_proximity",
    description="Highlight features near other specific features using a rule-based style.",
    parameters={
        "type": "object",
        "properties": {
            "measurement_crs": MEASUREMENT_CRS,
            "target_layers": {"type": ["string", "array"], "items": {"type": "string"}},
            "reference_layers": {
                "type": ["string", "array"],
                "items": {"type": "string"},
            },
            "distance": {"type": "number"},
            "highlight_color": {"type": "string"},
        },
        "required": ["target_layers", "reference_layers"],
    },
)
def _tool_highlight_features_by_proximity(
    iface, args: dict[str, Any]
) -> dict[str, Any]:
    t_input = args.get("target_layers", [])
    r_input = args.get("reference_layers", [])
    distance = float(args.get("distance", 50.0))
    color = str(args.get("highlight_color", "#ff0000"))

    if isinstance(t_input, str):
        t_input = [t_input]
    if isinstance(r_input, str):
        r_input = [r_input]

    t_layers = [require_vector_layer(n) for n in t_input]
    r_layers = [require_vector_layer(n) for n in r_input]

    if not t_layers or not r_layers:
        raise ValueError("Supply both target and reference layers")
    if not QColor(color).isValid():
        raise ValueError("Invalid highlight color")
    if distance < 0:
        raise ValueError("Distance must be nonnegative")
    total_highlighted = 0
    changes = []

    for t_layer in t_layers:
        crs = measurement_crs(t_layer, args)
        project = transformer(t_layer, crs)
        ref_indices = [(rl, index_layer(rl, crs)) for rl in r_layers]
        near_ids = []
        for feat in t_layer.getFeatures():
            geom = project(feat)
            for r_layer, index in ref_indices:
                same_layer = t_layer.id() == r_layer.id()
                neighbors = index.nearestNeighbor(geom, 2 if same_layer else 1)
                if any((n != feat.id() or not same_layer) and
                       0 <= geom.distance(index.geometry(n)) <= distance for n in neighbors):
                    near_ids.append(feat.id())
                    break

        if near_ids:
            total_highlighted += len(near_ids)

            filter_str = "$id IN (" + ",".join(str(i) for i in near_ids) + ")"
            root_rule = QgsRuleBasedRenderer.Rule(None)

            sym_high = QgsSymbol.defaultSymbol(t_layer.geometryType())
            sym_high.setColor(QColor(color))
            root_rule.appendChild(
                QgsRuleBasedRenderer.Rule(sym_high, label="Near", filterExp=filter_str)
            )

            sym_def = QgsSymbol.defaultSymbol(t_layer.geometryType())
            root_rule.appendChild(
                QgsRuleBasedRenderer.Rule(sym_def, label="Others", filterExp="ELSE")
            )

            changes.append((t_layer, QgsRuleBasedRenderer(root_rule)))

    apply_renderers(changes, "proximity highlighting")
    refresh_canvas(iface)
    return {"ok": True, "count": total_highlighted}


# ── qgis_color_by_expression ─────────────────────────────────────────


@registry.register(
    name="qgis_color_by_expression",
    description="Categorize style of a layer by an expression.",
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "expression": {"type": "string"},
            "color_above": {"type": "string"},
            "color_below": {"type": "string"},
        },
        "required": ["layer_name", "expression"],
    },
)
def _tool_color_by_expression(iface, args: dict[str, Any]) -> dict[str, Any]:
    from qgis.core import QgsCategorizedSymbolRenderer, QgsRendererCategory

    layer = require_vector_layer(args["layer_name"])
    expression = str(args["expression"])

    prepare_expression(layer, expression)
    sym_above = QgsSymbol.defaultSymbol(layer.geometryType())
    sym_above.setColor(QColor(str(args.get("color_above", "#ff0000"))))

    sym_below = QgsSymbol.defaultSymbol(layer.geometryType())
    sym_below.setColor(QColor(str(args.get("color_below", "#0000ff"))))

    cat_above = QgsRendererCategory(1, sym_above, "Above threshold")
    cat_below = QgsRendererCategory(0, sym_below, "Below threshold")

    apply_renderer(layer, QgsCategorizedSymbolRenderer(expression, [cat_above, cat_below]))
    layer.triggerRepaint()
    refresh_canvas(iface)

    return {"ok": True}


# ── qgis_style_features_by_expression ────────────────────────────────


@registry.register(
    name="qgis_style_features_by_expression",
    description="Apply a color to features matching an expression using rule-based rendering.",
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "expression": {"type": "string"},
            "color": {"type": "string"},
        },
        "required": ["layer_name", "expression", "color"],
    },
)
def _tool_style_features_by_expression(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = require_vector_layer(args["layer_name"])
    expression = str(args["expression"])
    color = str(args.get("color", "#ff0000"))

    if not QColor(color).isValid():
        raise ValueError("Invalid color")
    count = sum(1 for _ in matching_ids(layer, expression, is_cancel_requested))
    renderer = layer.renderer()
    current_sym = (renderer.symbol() if callable(getattr(renderer, "symbol", None))
                   else QgsSymbol.defaultSymbol(layer.geometryType()))
    sym_matched = current_sym.clone()
    sym_matched.setColor(QColor(color))
    sym_default = current_sym.clone()
    root = QgsRuleBasedRenderer.Rule(None)

    matched_rule = QgsRuleBasedRenderer.Rule(sym_matched)
    matched_rule.setFilterExpression(expression)
    matched_rule.setLabel("Matched")
    root.appendChild(matched_rule)

    else_rule = QgsRuleBasedRenderer.Rule(sym_default)
    else_rule.setIsElse(True)
    else_rule.setLabel("Other")
    root.appendChild(else_rule)

    apply_renderer(layer, QgsRuleBasedRenderer(root))
    layer.triggerRepaint()

    refresh_canvas(iface)

    return {"ok": True, "layer_name": layer.name(), "color": color, "matched": count}


# ── qgis_apply_rule_based_style ──────────────────────────────────────


@registry.register(
    name="qgis_apply_rule_based_style",
    description="Apply a custom rule-based style to a layer.",
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "rules": {"type": "array", "items": {"type": "object"}},
        },
        "required": ["layer_name", "rules"],
    },
)
def _tool_apply_rule_based_style(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = require_vector_layer(args["layer_name"])
    root_rule = QgsRuleBasedRenderer.Rule(None)

    if not args.get("rules"):
        raise ValueError("At least one style rule is required")
    for r in args["rules"]:
        symbol = QgsSymbol.defaultSymbol(layer.geometryType())
        if "color" in r:
            symbol.setColor(QColor(r["color"]))

        rule = QgsRuleBasedRenderer.Rule(symbol)

        expr = r.get("filter_exp", r.get("expression", ""))
        if expr.strip().upper() == "ELSE":
            rule.setIsElse(True)
        elif expr:
            prepare_expression(layer, expr)
            rule.setFilterExpression(expr)
        rule.setLabel(str(r.get("label", expr)))

        root_rule.appendChild(rule)

    apply_renderer(layer, QgsRuleBasedRenderer(root_rule))
    layer.triggerRepaint()
    refresh_canvas(iface)

    return {"ok": True}


# ── qgis_apply_categorized_style ─────────────────────────────────────


@registry.register(
    name="qgis_apply_categorized_style",
    description=(
        "Apply a categorized symbol renderer to a vector layer based on unique "
        "values in a field. Optionally provide a color_map as {value: '#hex'}; "
        "otherwise colors are auto-generated."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "field_name": {
                "type": "string",
                "description": "Field to categorize on.",
            },
            "color_map": {
                "type": "object",
                "description": "Optional mapping of {value: '#hex_color'}.",
                "additionalProperties": {"type": "string"},
            },
        },
        "required": ["layer_name", "field_name"],
    },
)
def _tool_apply_categorized_style(iface, args: dict[str, Any]) -> dict[str, Any]:
    from qgis.core import QgsCategorizedSymbolRenderer, QgsRendererCategory

    layer = require_vector_layer(args["layer_name"])
    field_name = str(args["field_name"])
    color_map = args.get("color_map", {})

    # Collect unique values
    idx = layer.fields().indexFromName(field_name)
    if idx < 0:
        raise ValueError(f"Field {field_name!r} not found on layer {layer.name()!r}")

    unique_vals = sorted(
        {feat.attribute(field_name) for feat in layer.getFeatures()
         if feat.attribute(field_name) is not None},
        key=lambda x: str(x),
    )

    # Build categories
    categories = []
    for i, val in enumerate(unique_vals):
        sym = QgsSymbol.defaultSymbol(layer.geometryType())
        hex_color = color_map.get(str(val))
        if hex_color:
            sym.setColor(QColor(hex_color))
        else:
            # Generate distinct colors using HSL
            hue = int((360 / max(len(unique_vals), 1)) * i) % 360
            sym.setColor(QColor.fromHsl(hue, 200, 140))
        categories.append(QgsRendererCategory(val, sym, str(val)))


    renderer = QgsCategorizedSymbolRenderer(field_name, categories)
    apply_renderer(layer, renderer)
    layer.triggerRepaint()
    refresh_canvas(iface)

    return {"ok": True, "layer_name": layer.name(), "categories": len(categories)}


# ── qgis_apply_graduated_style ───────────────────────────────────────


@registry.register(
    name="qgis_apply_graduated_style",
    description=(
        "Apply a graduated symbol renderer to a vector layer based on a numeric field. "
        "Supports classification modes: equal_interval, quantile, natural_breaks, std_dev."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "field_name": {
                "type": "string",
                "description": "Numeric field to classify on.",
            },
            "num_classes": {
                "type": "integer",
                "description": "Number of classes/bins (default 5).",
            },
            "mode": {
                "type": "string",
                "enum": ["equal_interval", "quantile", "natural_breaks", "std_dev"],
                "description": "Classification mode (default: equal_interval).",
            },
            "color_ramp_name": {
                "type": "string",
                "description": "Name of a QGIS color ramp (e.g. 'Spectral', 'RdYlGn', 'Blues'). Default: 'Spectral'.",
            },
        },
        "required": ["layer_name", "field_name"],
    },
)
def _tool_apply_graduated_style(iface, args: dict[str, Any]) -> dict[str, Any]:
    from qgis.core import (
        QgsGraduatedSymbolRenderer, QgsStyle, QgsClassificationEqualInterval,
        QgsClassificationQuantile, QgsClassificationJenks, QgsClassificationStandardDeviation,
    )

    layer = require_vector_layer(args["layer_name"])
    field_name = str(args["field_name"])
    num_classes = int(args.get("num_classes", 5))
    mode_str = str(args.get("mode", "equal_interval")).lower()
    ramp_name = str(args.get("color_ramp_name", "Spectral"))

    idx = layer.fields().indexFromName(field_name)
    if idx < 0:
        raise ValueError(f"Field {field_name!r} not found on layer {layer.name()!r}")

    methods = {
        "equal_interval": QgsClassificationEqualInterval,
        "quantile": QgsClassificationQuantile,
        "natural_breaks": QgsClassificationJenks,
        "std_dev": QgsClassificationStandardDeviation,
    }
    if mode_str not in methods or num_classes < 1:
        raise ValueError("Choose a supported graduation method and a positive class count")
    if not layer.fields().at(idx).isNumeric():
        raise ValueError("Graduated styles require a numeric field")
    renderer = QgsGraduatedSymbolRenderer()
    renderer.setClassAttribute(field_name)
    renderer.setSourceSymbol(QgsSymbol.defaultSymbol(layer.geometryType()))

    # Get color ramp from QGIS style
    style = QgsStyle.defaultStyle()
    ramp = style.colorRamp(ramp_name)
    if ramp is None:
        # Fallback: try a few common names
        for fallback in ("Spectral", "RdYlGn", "Blues", "Reds"):
            ramp = style.colorRamp(fallback)
            if ramp:
                break
    if ramp:
        renderer.setSourceColorRamp(ramp)


    renderer.setClassificationMethod(methods[mode_str]())
    renderer.updateClasses(layer, num_classes)
    if not renderer.ranges():
        raise ValueError("No classes could be calculated")
    apply_renderer(layer, renderer)
    layer.triggerRepaint()
    refresh_canvas(iface)

    return {
        "ok": True,
        "layer_name": layer.name(),
        "classes": len(renderer.ranges()),
        "mode": mode_str,
    }

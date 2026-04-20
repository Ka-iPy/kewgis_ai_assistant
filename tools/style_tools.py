"""Styling AI tools — color by expression, rule-based styles, proximity highlighting."""

from __future__ import annotations

from typing import Any

from qgis.core import (
    QgsRuleBasedRenderer,
    QgsSpatialIndex,
    QgsSymbol,
)
from qgis.PyQt.QtGui import QColor

from .helpers import refresh_canvas, require_vector_layer, revert_renderer
from .registry import registry
from .state import tracker


# ── qgis_highlight_features_by_proximity ─────────────────────────────


@registry.register(
    name="qgis_highlight_features_by_proximity",
    description="Highlight features near other specific features using a rule-based style.",
    parameters={
        "type": "object",
        "properties": {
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

    ref_indices = [(rl, QgsSpatialIndex(rl.getFeatures())) for rl in r_layers]
    total_highlighted = 0

    for t_layer in t_layers:
        near_ids = []
        for feat in t_layer.getFeatures():
            for r_layer, index in ref_indices:
                same_layer = t_layer.id() == r_layer.id()
                neighbors = index.nearestNeighbor(
                    feat.geometry(), 2 if same_layer else 1, maxDistance=distance
                )
                if any(n != feat.id() or not same_layer for n in neighbors):
                    near_ids.append(feat.id())
                    break

        if near_ids:
            total_highlighted += len(near_ids)
            saved_renderer = t_layer.renderer().clone()
            tracker.push(revert_renderer, t_layer.name(), saved_renderer)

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

            t_layer.setRenderer(QgsRuleBasedRenderer(root_rule))
            t_layer.triggerRepaint()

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

    sym_above = QgsSymbol.defaultSymbol(layer.geometryType())
    sym_above.setColor(QColor(str(args.get("color_above", "#ff0000"))))

    sym_below = QgsSymbol.defaultSymbol(layer.geometryType())
    sym_below.setColor(QColor(str(args.get("color_below", "#0000ff"))))

    cat_above = QgsRendererCategory(1, sym_above, "Above threshold")
    cat_below = QgsRendererCategory(0, sym_below, "Below threshold")

    layer.setRenderer(QgsCategorizedSymbolRenderer(expression, [cat_above, cat_below]))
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
    from qgis.core import (
        QgsExpression,
        QgsExpressionContext,
        QgsExpressionContextUtils,
        QgsSingleSymbolRenderer,
    )

    layer = require_vector_layer(args["layer_name"])
    expression = str(args["expression"])
    color = str(args.get("color", "#ff0000"))

    # Safely extract a symbol from any renderer type
    renderer = layer.renderer()
    current_sym = None
    if renderer is not None:
        if isinstance(renderer, QgsSingleSymbolRenderer):
            current_sym = renderer.symbol()
        elif isinstance(renderer, QgsRuleBasedRenderer):
            # Grab the symbol from the first child rule, if any
            children = renderer.rootRule().children()
            if children and children[0].symbol():
                current_sym = children[0].symbol()
        elif hasattr(renderer, "symbols"):
            # Handles QgsCategorizedSymbolRenderer, QgsGraduatedSymbolRenderer, etc.
            ctx = QgsExpressionContext()
            ctx.appendScopes(QgsExpressionContextUtils.layerScopes(layer))
            syms = renderer.symbols(ctx)
            if syms:
                current_sym = syms[0]
    if current_sym is None:
        current_sym = QgsSymbol.defaultSymbol(layer.geometryType())

    sym_matched = current_sym.clone()
    sym_matched.setColor(QColor(color))
    sym_default = current_sym.clone()

    root = QgsRuleBasedRenderer.Rule(None)

    matched_rule = QgsRuleBasedRenderer.Rule(sym_matched)
    matched_rule.setFilterExpression(expression)
    matched_rule.setLabel("Matched")
    root.appendChild(matched_rule)

    else_rule = QgsRuleBasedRenderer.Rule(sym_default)
    else_rule.setFilterExpression("")
    else_rule.setLabel("Other")
    root.appendChild(else_rule)

    layer.setRenderer(QgsRuleBasedRenderer(root))
    layer.triggerRepaint()

    # Count matched features using QgsExpression
    expr = QgsExpression(expression)
    ctx = QgsExpressionContext()
    ctx.appendScopes(QgsExpressionContextUtils.layerScopes(layer))
    count = 0
    for feat in layer.getFeatures():
        ctx.setFeature(feat)
        if expr.evaluate(ctx):
            count += 1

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

    for r in args.get("rules", []):
        symbol = QgsSymbol.defaultSymbol(layer.geometryType())
        if "color" in r:
            symbol.setColor(QColor(r["color"]))

        rule = QgsRuleBasedRenderer.Rule(symbol)

        expr = r.get("filter_exp", r.get("expression", ""))
        if expr != "ELSE":
            rule.setFilterExpression(expr)

        root_rule.appendChild(rule)

    layer.setRenderer(QgsRuleBasedRenderer(root_rule))
    layer.triggerRepaint()
    refresh_canvas(iface)

    return {"ok": True}

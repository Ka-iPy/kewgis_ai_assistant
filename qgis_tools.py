"""OpenAI-style tool definitions and QGIS-side execution (create layers, draw WKT, edit attributes)."""

from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import traceback
import urllib.parse
import urllib.request
from typing import Any, Callable, Optional

from qgis.core import (
    Qgis,
    QgsFeature,
    QgsField,
    QgsGeometry,
    QgsMapLayer,
    QgsProject,
    QgsRuleBasedRenderer,
    QgsSettings,
    QgsSingleSymbolRenderer,
    QgsSpatialIndex,
    QgsSymbol,
    QgsVectorLayer,
    QgsWkbTypes,
    QgsExpression,
    QgsExpressionContext,
    QgsExpressionContextUtils,
    QgsFeatureRequest,
)
from qgis.PyQt.QtCore import QVariant
from qgis.PyQt.QtGui import QColor

# =====================================================================
# State Tracking & Agents
# =====================================================================


class ActionTracker:
    """Helper to track state for undo operations."""

    def __init__(self):
        self.history: list[tuple[Any, tuple[Any, ...], dict[str, Any]]] = []
        self._is_undoing = False

    def push(self, revert_func: Any, *args: Any, **kwargs: Any) -> None:
        if self._is_undoing:
            return
        self.history.append((revert_func, args, kwargs))

    def pop_and_undo(self) -> tuple[bool, str]:
        if not self.history:
            return False, "Nothing to revert."
        self._is_undoing = True
        revert_func, args, kwargs = self.history.pop()
        try:
            revert_func(*args, **kwargs)
            return True, "Last action successfully reverted."
        except Exception as e:
            return False, f"Revert failed: {str(e)}"
        finally:
            self._is_undoing = False


_tracker = ActionTracker()

MAX_STEPS = 8
MAX_RETRIES = 2


class WorkflowAgent:
    def __init__(self, iface, url, api_key, model):
        self.iface = iface
        self.url = url
        self.api_key = api_key
        self.model = model

    def plan(self, goal: str, context: str) -> list:
        from .ai_client import chat_completion

        system_prompt = (
            "You are a GIS planner. Break the goal into steps using available tools. "
            "Return JSON list of steps: [{tool, args, description}]"
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"Goal: {goal}\nContext: {context}"},
        ]
        result = chat_completion(self.url, self.api_key, self.model, messages)
        try:
            return json.loads(result.assistant_message.get("content", "[]"))
        except Exception:
            return []

    def execute_step(self, step: dict) -> dict:
        tool = step.get("tool")
        args = step.get("args", {})
        return json.loads(execute_tool(tool, args, self.iface))

    def verify(self, goal: str, history: list) -> bool:
        from .ai_client import chat_completion

        system_prompt = (
            "You are a GIS QA system. Answer ONLY true or false. "
            "Did the steps achieve the goal?"
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps({"goal": goal, "history": history})},
        ]
        result = chat_completion(self.url, self.api_key, self.model, messages)
        return "true" in result.assistant_message.get("content", "false").lower()

    def replan(self, goal: str, history: list) -> list:
        from .ai_client import chat_completion

        system_prompt = "Previous plan failed. Generate a corrected plan. Return JSON list of steps."
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps({"goal": goal, "history": history})},
        ]
        result = chat_completion(self.url, self.api_key, self.model, messages)
        try:
            return json.loads(result.assistant_message.get("content", "[]"))
        except Exception:
            return []

    def run(self, goal: str, context: str) -> dict:
        history = []
        plan = self.plan(goal, context)
        if not plan:
            return {"ok": False, "error": "Planning failed"}

        for attempt in range(MAX_RETRIES):
            for step in plan[:MAX_STEPS]:
                result = self.execute_step(step)
                history.append({"step": step, "result": result})
                if not result.get("ok", False):
                    break
            if self.verify(goal, history):
                return {"ok": True, "steps": history}
            plan = self.replan(goal, history)

        return {"ok": False, "error": "Could not complete workflow", "history": history}


# =====================================================================
# Tool Registry
# =====================================================================


class ToolRegistry:
    """Manages available AI tools and routes execution seamlessly."""

    def __init__(self):
        self.tools: list[dict[str, Any]] = []
        self.handlers: dict[str, Callable] = {}

    def register(self, name: str, description: str, parameters: dict) -> Callable:
        """Decorator to register a function as an OpenAI-compatible tool."""

        def decorator(func: Callable):
            schema = {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description,
                    "parameters": parameters,
                },
            }
            self.tools.append(schema)
            self.handlers[name] = func
            return func

        return decorator

    def execute(self, name: str, args: dict[str, Any], iface) -> str:
        """Executes a tool by name and safely handles exceptions."""
        if name not in self.handlers:
            return json.dumps({"ok": False, "error": f"Unknown tool: {name}"})

        try:
            result = self.handlers[name](iface, args)
            return json.dumps(result, ensure_ascii=False)
        except ValueError as e:
            # ValueErrors represent expected usage errors (like missing layers)
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)
        except Exception as e:
            # Broad catch to ensure QGIS never crashes from an AI request
            tb = traceback.format_exc()
            return json.dumps(
                {
                    "ok": False,
                    "error": f"Internal Tool Error: {str(e)}",
                    "traceback": tb,
                },
                ensure_ascii=False,
            )


registry = ToolRegistry()


# =====================================================================
# Core GIS Utilities & Helpers
# =====================================================================

_GEOM_URI = {
    "point": "Point",
    "line": "LineString",
    "polygon": "Polygon",
    "multipoint": "MultiPoint",
    "multiline": "MultiLineString",
    "multipolygon": "MultiPolygon",
}

_QVARIANT = {
    "string": QVariant.String,
    "integer": QVariant.Int,
    "double": QVariant.Double,
    "boolean": QVariant.Bool,
}


def _refresh_canvas(iface):
    """Safely refreshes the map canvas."""
    if iface is not None:
        c = iface.mapCanvas()
        if c is not None:
            c.refresh()


def _iface_canvas_crs_authid(iface) -> str:
    if iface is None or iface.mapCanvas() is None:
        return "EPSG:4326"
    return iface.mapCanvas().mapSettings().destinationCrs().authid() or "EPSG:4326"


def _require_layer(layer_name: str) -> QgsMapLayer:
    """Finds a layer by name (case-insensitive) or raises a clean ValueError."""
    if not layer_name:
        raise ValueError("layer_name is required")
    target = layer_name.lower().strip()
    for layer in QgsProject.instance().mapLayers().values():
        if layer.name().lower() == target:
            return layer
    raise ValueError(f"Layer not found: {layer_name!r}")


def _require_vector_layer(layer_name: str) -> QgsVectorLayer:
    """Finds a vector layer by name or raises a clean ValueError."""
    layer = _require_layer(layer_name)
    if layer.type() != QgsMapLayer.VectorLayer:
        raise ValueError(f"Layer {layer_name!r} is not a vector layer")
    return layer  # type: ignore


# =====================================================================
# Undo/Revert Implementations
# =====================================================================


def _revert_set_color(layer_name: str, prev_color: str) -> None:
    try:
        layer = _require_vector_layer(layer_name)
        color = QColor(prev_color)
        if color.isValid() and layer.renderer().symbol() is not None:
            layer.renderer().symbol().setColor(color)
            layer.triggerRepaint()
    except ValueError:
        pass


def _revert_add_features(
    layer_name: str, feature_data: list[dict[str, Any]]
) -> None:
    """Re-add serialised features to a layer (true undo for add-WKT)."""
    try:
        layer = _require_vector_layer(layer_name)
        feats: list[QgsFeature] = []
        for fd in feature_data:
            feat = QgsFeature(layer.fields())
            feat.setGeometry(QgsGeometry.fromWkt(fd["wkt"]))
            for fname, fval in fd.get("attributes", {}).items():
                idx = layer.fields().indexFromName(fname)
                if idx >= 0:
                    feat.setAttribute(idx, fval)
            feats.append(feat)

        if layer.startEditing():
            for feat in feats:
                layer.addFeature(feat)
            layer.commitChanges()
        layer.updateExtents()
        layer.triggerRepaint()
    except Exception:  # noqa: BLE001
        pass


def _revert_delete_features(layer_name: str, feature_ids: list[int]) -> None:
    """Delete features by ID (used to undo an *import* of external features)."""
    try:
        layer = _require_vector_layer(layer_name)
        if layer.startEditing():
            layer.deleteFeatures(feature_ids)
            layer.commitChanges()
        layer.triggerRepaint()
    except ValueError:
        pass


def _revert_renderer(layer_name: str, saved_renderer: Any) -> None:
    try:
        layer = _require_vector_layer(layer_name)
        layer.setRenderer(saved_renderer)
        layer.triggerRepaint()
    except ValueError:
        pass


# =====================================================================
# Tool Implementations
# =====================================================================


def _coerce_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.lower() in ("true", "1", "yes", "on")
    return bool(val)


@registry.register(
    name="qgis_create_memory_layer",
    description=(
        "Create a new temporary in-memory vector layer, add it to the project, "
        "and optionally make it the active layer. Prefer this for new drawings "
        "unless the user explicitly asked to modify an existing file-backed layer. "
        "WKT you add later must use the same CRS as crs_authid."
    ),
    parameters={
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "Layer name shown in the legend.",
            },
            "geometry_type": {"type": "string", "enum": list(_GEOM_URI.keys())},
            "crs_authid": {
                "type": "string",
                "description": "CRS auth id, e.g. EPSG:4326. If omitted, uses canvas CRS.",
            },
            "fields": {
                "type": "array",
                "description": "Optional non-geometry fields to create.",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "type": {
                            "type": "string",
                            "enum": ["string", "integer", "double", "boolean"],
                        },
                    },
                    "required": ["name", "type"],
                },
            },
            "make_active": {
                "type": "boolean",
                "description": "If true, set this layer as active.",
            },
        },
        "required": ["name", "geometry_type"],
    },
)
def _tool_create_memory_layer(iface, args: dict[str, Any]) -> dict[str, Any]:
    name = str(args["name"]).strip()
    gtype = str(args["geometry_type"]).lower().strip()
    if gtype not in _GEOM_URI:
        raise ValueError(f"Invalid geometry_type: {gtype}")

    crs = (args.get("crs_authid") or "").strip() or _iface_canvas_crs_authid(iface)
    uri = f"{_GEOM_URI[gtype]}?crs={crs}"

    layer = QgsVectorLayer(uri, name, "memory")
    if not layer.isValid():
        raise ValueError(f"Could not create memory layer with URI {uri!r}")

    if fields_spec := args.get("fields"):
        qfields = [
            QgsField(str(f["name"]), _QVARIANT[str(f["type"]).lower()])
            for f in fields_spec
        ]
        layer.dataProvider().addAttributes(qfields)
        layer.updateFields()

    QgsProject.instance().addMapLayer(layer)

    if _coerce_bool(args.get("make_active")) and iface is not None:
        iface.setActiveLayer(layer)

    _refresh_canvas(iface)

    return {
        "ok": True,
        "layer_name": layer.name(),
        "crs_authid": crs,
        "geometry_type": gtype,
        "fields": [f.name() for f in layer.fields()],
    }


@registry.register(
    name="qgis_add_wkt_features",
    description="Add one or more features from WKT geometry strings to a vector layer.",
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "features": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "wkt": {"type": "string"},
                        "attributes": {"type": "object", "additionalProperties": True},
                    },
                    "required": ["wkt"],
                },
            },
        },
        "required": ["layer_name", "features"],
    },
)
def _tool_add_wkt_features(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = _require_vector_layer(args["layer_name"])
    features_spec = args.get("features", [])
    if not features_spec:
        raise ValueError("features must be a non-empty array")

    feats: list[QgsFeature] = []
    undo_data: list[dict[str, Any]] = []  # serialised for true undo
    for spec in features_spec:
        wkt = str(spec["wkt"]).strip()
        geom = QgsGeometry.fromWkt(wkt)
        if geom.isNull() or geom.isEmpty():
            raise ValueError(f"Invalid or empty WKT: {wkt[:200]}")

        # ── Geometry type validation ──────────────────────────────────
        geom_category = QgsWkbTypes.geometryType(geom.wkbType())
        if geom_category != layer.geometryType():
            expected = QgsWkbTypes.geometryDisplayString(layer.geometryType())
            got = QgsWkbTypes.geometryDisplayString(geom_category)
            raise ValueError(
                f"Geometry type mismatch: layer expects {expected}, WKT is {got}"
            )

        feat = QgsFeature(layer.fields())
        feat.setGeometry(geom)

        attrs = spec.get("attributes", {})
        for key, val in attrs.items():
            idx = layer.fields().indexFromName(str(key))
            if idx < 0:
                raise ValueError(f"Unknown field {key!r} on layer {layer.name()!r}")
            feat.setAttribute(idx, val)
        feats.append(feat)
        undo_data.append({"wkt": wkt, "attributes": dict(attrs)})

    # ── Unified editing API (works for both memory and file layers) ───
    if not layer.isEditable() and not layer.startEditing():
        raise ValueError("Could not start editing on layer")

    for feat in feats:
        if not layer.addFeature(feat):
            layer.rollBack()
            raise ValueError(
                "addFeature rejected (geometry/type mismatch or read-only?)"
            )

    if not layer.commitChanges():
        err = layer.commitError() or "commitChanges failed"
        layer.rollBack()
        raise ValueError(err)

    layer.updateExtents()
    layer.triggerRepaint()
    _refresh_canvas(iface)

    added_ids = [f.id() for f in feats]
    # Push a TRUE undo: re-add the same features if user undoes
    _tracker.push(_revert_add_features, layer.name(), undo_data)

    return {"ok": True, "added": len(feats), "feature_ids": added_ids}


@registry.register(
    name="qgis_update_feature_attributes",
    description="Update attribute values on an existing feature by its feature id (FID).",
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "feature_id": {"type": "integer"},
            "attributes": {"type": "object", "additionalProperties": True},
        },
        "required": ["layer_name", "feature_id", "attributes"],
    },
)
def _tool_update_feature_attributes(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = _require_vector_layer(args["layer_name"])
    fid = int(args["feature_id"])
    attrs = args.get("attributes", {})

    if not attrs:
        raise ValueError("attributes must be a non-empty object")

    if not layer.startEditing():
        raise ValueError("Could not start editing layer")

    for key, val in attrs.items():
        idx = layer.fields().indexFromName(str(key))
        if idx < 0:
            layer.rollBack()
            raise ValueError(f"Unknown field {key!r}")
        if not layer.changeAttributeValue(fid, idx, val):
            layer.rollBack()
            raise ValueError(
                f"changeAttributeValue failed for FID {fid}, field {key!r}"
            )

    if not layer.commitChanges():
        err = layer.commitError() or "commit failed"
        layer.rollBack()
        raise ValueError(err)

    layer.triggerRepaint()
    _refresh_canvas(iface)

    return {
        "ok": True,
        "layer_name": layer.name(),
        "feature_id": fid,
        "updated_fields": list(attrs.keys()),
    }


@registry.register(
    name="qgis_set_vector_layer_color",
    description="Change the default rendering color of an entire vector layer.",
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "color": {
                "type": "string",
                "description": "Color name or Hex code (e.g. '#FFFF00').",
            },
        },
        "required": ["layer_name", "color"],
    },
)
def _tool_set_layer_color(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = _require_vector_layer(args["layer_name"])
    color = QColor(str(args["color"]))

    if not color.isValid():
        raise ValueError(f"Invalid color name or hex code: {args['color']!r}")

    # Store the FULL renderer so complex styles (rule-based, graduated, etc.)
    # survive an undo rather than just a single colour hex.
    prev_renderer = layer.renderer().clone()

    new_symbol = QgsSymbol.defaultSymbol(layer.geometryType())
    if new_symbol is None:
        raise ValueError("Could not generate a default symbol for this layer.")

    new_symbol.setColor(color)
    layer.setRenderer(QgsSingleSymbolRenderer(new_symbol))
    layer.triggerRepaint()

    _tracker.push(_revert_renderer, layer.name(), prev_renderer)
    _refresh_canvas(iface)

    return {"ok": True, "layer_name": layer.name(), "color": color.name()}


@registry.register(
    name="qgis_set_active_layer",
    description="Set the active layer by its legend name (first match wins).",
    parameters={
        "type": "object",
        "properties": {"layer_name": {"type": "string"}},
        "required": ["layer_name"],
    },
)
def _tool_set_active_layer(iface, args: dict[str, Any]) -> dict[str, Any]:
    if iface is None:
        raise ValueError("iface not available")
    layer = _require_layer(args["layer_name"])
    iface.setActiveLayer(layer)
    return {"ok": True, "active_layer": layer.name()}


@registry.register(
    name="qgis_refresh_map",
    description="Redraw the map canvas after geometry or style changes.",
    parameters={"type": "object", "properties": {}},
)
def _tool_refresh_map(iface, _args: dict[str, Any]) -> dict[str, Any]:
    _refresh_canvas(iface)
    return {"ok": True}


@registry.register(
    name="qgis_revert_last_action",
    description="Revert the last GIS action performed by the AI assistant.",
    parameters={"type": "object", "properties": {}},
)
def _tool_revert_last_action(iface, _args: dict[str, Any]) -> dict[str, Any]:
    success, message = _tracker.pop_and_undo()
    if success:
        _refresh_canvas(iface)
    return {"ok": success, "message": message}


from qgis.core import (  # these are already imported; shown for clarity
    QgsMapLayer,
    QgsVectorLayer,
    QgsWkbTypes,
)


# ── NEW: qgis_list_layers ────────────────────────────────────────────


@registry.register(
    name="qgis_list_layers",
    description=(
        "List every layer in the QGIS project with its type, geometry type, "
        "feature count, CRS, visibility, and field names. "
        "Use this first whenever you need to discover what layers exist."
    ),
    parameters={"type": "object", "properties": {}},
)
def _tool_list_layers(iface, _args: dict[str, Any]) -> dict[str, Any]:
    project = QgsProject.instance()
    active = iface.activeLayer() if iface else None
    tree_root = project.layerTreeRoot()

    _GEOM_NAMES = {
        QgsWkbTypes.PointGeometry: "Point",
        QgsWkbTypes.LineGeometry: "Line",
        QgsWkbTypes.PolygonGeometry: "Polygon",
    }

    layers_out = []
    for layer in project.mapLayers().values():
        node = tree_root.findLayer(layer.id()) if tree_root else None
        visible = node.isVisible() if node else True

        entry: dict[str, Any] = {
            "name": layer.name(),
            "is_active": layer == active,
            "is_visible": visible,
            "crs": layer.crs().authid() or "?",
        }

        if layer.type() == QgsMapLayer.VectorLayer and isinstance(
            layer, QgsVectorLayer
        ):
            entry["type"] = "vector"
            entry["geometry_type"] = _GEOM_NAMES.get(layer.geometryType(), "Unknown")
            entry["feature_count"] = layer.featureCount()
            entry["selected_count"] = layer.selectedFeatureCount()
            entry["fields"] = [f.name() for f in layer.fields()]
        elif layer.type() == QgsMapLayer.RasterLayer:
            entry["type"] = "raster"
        else:
            entry["type"] = "other"

        layers_out.append(entry)

    return {"ok": True, "layers": layers_out, "count": len(layers_out)}


# ── NEW: qgis_get_layer_info ─────────────────────────────────────────


@registry.register(
    name="qgis_get_layer_info",
    description=(
        "Get rich metadata for a specific layer: geometry type, CRS, spatial extent, "
        "feature count, all field names with data types, and sample data rows. "
        "ALWAYS call this before writing attribute expressions or Python code that "
        "references a layer — never guess field names."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {
                "type": "string",
                "description": "Name of the layer to inspect.",
            },
            "sample_rows": {
                "type": "integer",
                "description": "Number of sample feature rows to return (0–10, default 5).",
            },
        },
        "required": ["layer_name"],
    },
)
def _tool_get_layer_info(iface, args: dict[str, Any]) -> dict[str, Any]:
    from qgis.PyQt.QtCore import QVariant

    _FIELD_TYPES: dict[int, str] = {
        QVariant.String: "string",
        QVariant.Int: "integer",
        QVariant.Double: "double",
        QVariant.Bool: "boolean",
        QVariant.Date: "date",
        QVariant.DateTime: "datetime",
        QVariant.LongLong: "integer",
        QVariant.UInt: "integer",
        QVariant.ULongLong: "integer",
    }

    layer = _require_layer(args["layer_name"])
    n_samples = max(0, min(10, int(args.get("sample_rows", 5))))

    info: dict[str, Any] = {
        "ok": True,
        "name": layer.name(),
        "crs": layer.crs().authid() or "?",
        "layer_type": "other",
    }

    if layer.type() == QgsMapLayer.RasterLayer:
        info["layer_type"] = "raster"
        ext = layer.extent()
        info["extent"] = {
            "xmin": round(ext.xMinimum(), 6),
            "ymin": round(ext.yMinimum(), 6),
            "xmax": round(ext.xMaximum(), 6),
            "ymax": round(ext.yMaximum(), 6),
        }
        return info

    if not (
        layer.type() == QgsMapLayer.VectorLayer and isinstance(layer, QgsVectorLayer)
    ):
        return info

    _GEOM_NAMES = {
        QgsWkbTypes.PointGeometry: "Point",
        QgsWkbTypes.LineGeometry: "Line",
        QgsWkbTypes.PolygonGeometry: "Polygon",
    }

    info["layer_type"] = "vector"
    info["geometry_type"] = _GEOM_NAMES.get(layer.geometryType(), "Unknown")
    info["feature_count"] = layer.featureCount()
    info["selected_count"] = layer.selectedFeatureCount()

    ext = layer.extent()
    info["extent"] = {
        "xmin": round(ext.xMinimum(), 6),
        "ymin": round(ext.yMinimum(), 6),
        "xmax": round(ext.xMaximum(), 6),
        "ymax": round(ext.yMaximum(), 6),
    }

    fields_info = [
        {"name": f.name(), "type": _FIELD_TYPES.get(f.type(), "other")}
        for f in layer.fields()
    ]
    info["fields"] = fields_info

    if n_samples > 0:
        field_names = [fi["name"] for fi in fields_info]
        samples = []
        for feat in layer.getFeatures():
            if len(samples) >= n_samples:
                break
            row: dict[str, Any] = {"fid": feat.id()}
            for fname in field_names:
                v = feat.attribute(fname)
                row[fname] = str(v)[:80] if v is not None else None
            if feat.hasGeometry():
                pt = feat.geometry().centroid().asPoint()
                row["_centroid_x"] = round(pt.x(), 6)
                row["_centroid_y"] = round(pt.y(), 6)
            samples.append(row)
        info["sample_rows"] = samples

    return info


# ── NEW: qgis_zoom_to_layer ──────────────────────────────────────────


@registry.register(
    name="qgis_zoom_to_layer",
    description="Zoom the map canvas to show the full extent of a layer.",
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
        },
        "required": ["layer_name"],
    },
)
def _tool_zoom_to_layer(iface, args: dict[str, Any]) -> dict[str, Any]:
    if iface is None:
        raise ValueError("iface not available")
    layer = _require_layer(args["layer_name"])
    iface.setActiveLayer(layer)
    iface.zoomToActiveLayer()
    return {"ok": True, "layer_name": layer.name()}


# ── NEW: qgis_set_layer_visibility ───────────────────────────────────


@registry.register(
    name="qgis_set_layer_visibility",
    description="Show or hide a layer in the map canvas and layer panel.",
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "visible": {
                "type": "boolean",
                "description": "True to show the layer, False to hide it.",
            },
        },
        "required": ["layer_name", "visible"],
    },
)
def _tool_set_layer_visibility(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = _require_layer(args["layer_name"])
    visible = _coerce_bool(args["visible"])

    tree_root = QgsProject.instance().layerTreeRoot()
    if tree_root is None:
        raise ValueError("Layer tree not available")
    node = tree_root.findLayer(layer.id())
    if node is None:
        raise ValueError(f"Layer '{layer.name()}' not found in layer tree")

    node.setItemVisibilityChecked(visible)
    _refresh_canvas(iface)
    return {"ok": True, "layer_name": layer.name(), "visible": visible}


@registry.register(
    name="qgis_get_features",
    description=(
        "Get features from a vector layer. Attributes are returned as "
        "{field_name: value} dictionaries (not positional lists). "
        "Supports optional expression filtering and pagination via limit/offset."
    ),
    parameters={
        "type": "object",
        "properties": {
            "layer_name": {"type": "string"},
            "limit": {
                "type": "integer",
                "description": "Maximum number of features to return (default 50).",
            },
            "offset": {
                "type": "integer",
                "description": "Number of features to skip for pagination (default 0).",
            },
            "expression": {
                "type": "string",
                "description": "Optional QGIS expression to filter returned features.",
            },
        },
        "required": ["layer_name"],
    },
)
def _tool_get_features(iface, args: dict[str, Any]) -> dict[str, Any]:
    from qgis.core import QgsExpression, QgsFeatureRequest

    layer = _require_vector_layer(args["layer_name"])
    limit = int(args.get("limit", 50))
    offset = int(args.get("offset", 0))
    expression = str(args.get("expression", "")).strip()

    request = QgsFeatureRequest()
    if expression:
        expr = QgsExpression(expression)
        if expr.hasParserError():
            raise ValueError(f"Invalid expression: {expr.parserErrorString()}")
        request.setFilterExpression(expression)

    field_names = [f.name() for f in layer.fields()]
    feats = []
    for i, feat in enumerate(layer.getFeatures(request)):
        if i < offset:
            continue
        if len(feats) >= limit:
            break

        centroid_x = centroid_y = None
        if feat.hasGeometry():
            pt = feat.geometry().centroid().asPoint()
            centroid_x = round(pt.x(), 6)
            centroid_y = round(pt.y(), 6)

        attrs: dict[str, Any] = {}
        for fname in field_names:
            v = feat.attribute(fname)
            attrs[fname] = str(v)[:200] if v is not None else None

        feats.append(
            {
                "id": feat.id(),
                "attributes": attrs,
                "centroid_x": centroid_x,
                "centroid_y": centroid_y,
            }
        )

    return {
        "ok": True,
        "fields": field_names,
        "features": feats,
        "total": layer.featureCount(),
        "offset": offset,
        "limit": limit,
    }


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
    layer = _require_vector_layer(args["layer_name"])
    target = _require_vector_layer(args["target_layer"])
    distance = float(args.get("distance", 50.0))

    # Build spatial index of every target feature.
    index = QgsSpatialIndex(target.getFeatures())

    # Build a lookup dict so we can retrieve target features by ID cheaply.
    target_by_id = {f.id(): f for f in target.getFeatures()}

    selected_ids = []
    for feat in layer.getFeatures():
        geom = feat.geometry()
        # Use a bounding-box search expanded by `distance` on each side — this
        # finds ALL candidate neighbours, not just an arbitrary fixed count.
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
    _refresh_canvas(iface)

    return {"ok": True, "selected": len(selected_ids)}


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

    t_layers = [_require_vector_layer(n) for n in t_input]
    r_layers = [_require_vector_layer(n) for n in r_input]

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
            _tracker.push(_revert_renderer, t_layer.name(), saved_renderer)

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

    _refresh_canvas(iface)
    return {"ok": True, "count": total_highlighted}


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
    layer = _require_vector_layer(args["layer_name"])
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
    _refresh_canvas(iface)

    return {"ok": True, "layer_name": output_name}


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
    la = _require_vector_layer(args["layer_a"])
    lb = _require_vector_layer(args["layer_b"])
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
    _refresh_canvas(iface)

    return {"ok": True, "layer_name": output_name, "features": len(feats)}


@registry.register(
    name="qgis_add_field_and_calculate",
    description=(
        "Add a new field to a vector layer and populate it using a QGIS expression. "
        "The expression is evaluated per feature using the proper QGIS expression engine. "
        "Examples: '$area', '$length', '\"population\" / $area', "
        '\'concat("name", " district")\'.'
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

    layer = _require_vector_layer(args["layer_name"])
    field_name = str(args["field_name"])
    expression_str = str(args["expression"])
    ftype_str = str(args.get("field_type", "double")).lower()
    ftype = _QVARIANT.get(ftype_str, QVariant.Double)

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
    _refresh_canvas(iface)

    return {
        "ok": True,
        "field_name": field_name,
        "field_type": ftype_str,
        "features_updated": layer.featureCount(),
        "eval_errors": errors,
    }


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
    src = _require_vector_layer(args["source_layer"])
    tgt = _require_vector_layer(args["target_layer"])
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
    _refresh_canvas(iface)

    return {"ok": True, "field_name": field_name}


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
    src = _require_vector_layer(args["source_layer"])
    tgt = _require_vector_layer(args["target_layer"])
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
    _refresh_canvas(iface)

    return {"ok": True, "field_name": field_name}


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

    layer = _require_vector_layer(args["layer_name"])
    expression = str(args["expression"])

    sym_above = QgsSymbol.defaultSymbol(layer.geometryType())
    sym_above.setColor(QColor(str(args.get("color_above", "#ff0000"))))

    sym_below = QgsSymbol.defaultSymbol(layer.geometryType())
    sym_below.setColor(QColor(str(args.get("color_below", "#0000ff"))))

    cat_above = QgsRendererCategory(1, sym_above, "Above threshold")
    cat_below = QgsRendererCategory(0, sym_below, "Below threshold")

    layer.setRenderer(QgsCategorizedSymbolRenderer(expression, [cat_above, cat_below]))
    layer.triggerRepaint()
    _refresh_canvas(iface)

    return {"ok": True}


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
    layer = _require_vector_layer(args["layer_name"])
    expression = str(args["expression"])
    color = str(args.get("color", "#ff0000"))

    current_sym = (
        layer.renderer().symbol()
        if layer.renderer()
        else QgsSymbol.defaultSymbol(layer.geometryType())
    )

    sym_matched = current_sym.clone()
    sym_matched.setColor(QColor(color))
    sym_default = current_sym.clone()

    renderer = layer.renderer()

    if isinstance(renderer, QgsRuleBasedRenderer):
        root = renderer.rootRule().clone()
        for child in list(root.children()):
            root.removeChild(child)
    else:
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

    count = sum(
        1
        for f in layer.getFeatures()
        if (hasattr(f, "evaluate") and f.evaluate(expression))
    )
    _refresh_canvas(iface)

    return {"ok": True, "layer_name": layer.name(), "color": color, "matched": count}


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
    import processing

    layer = _require_vector_layer(args["layer_name"])
    output_name = str(args.get("output_name", "extracted"))

    result = processing.run(
        "native:extractbyexpression",
        {
            "INPUT": layer,
            "EXPRESSION": str(args["expression"]),
            "OUTPUT": "memory:" + output_name,
        },
    )

    out_layer = result["OUTPUT"]
    out_layer.setName(output_name)
    QgsProject.instance().addMapLayer(out_layer)
    _refresh_canvas(iface)

    return {"ok": True, "layer_name": output_name, "count": out_layer.featureCount()}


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
    import processing

    algorithm_id = str(args.get("algorithm_id", ""))
    if not algorithm_id:
        raise ValueError("algorithm_id is required")

    result = processing.run(algorithm_id, args.get("params", {}))
    _refresh_canvas(iface)
    return {"ok": True, "result": str(result)[:500]}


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
    layer = _require_vector_layer(args["layer_name"])
    root_rule = QgsRuleBasedRenderer.Rule(None)

    for r in args.get("rules", []):
        symbol = QgsSymbol.defaultSymbol(layer.geometryType())
        if "color" in r:
            symbol.setColor(QColor(r["color"]))

        rule = QgsRuleBasedRenderer.Rule(symbol)

        # Backwards compatible check for filter_exp
        expr = r.get("filter_exp", r.get("expression", ""))
        if expr != "ELSE":
            rule.setFilterExpression(expr)

        root_rule.appendChild(rule)

    layer.setRenderer(QgsRuleBasedRenderer(root_rule))
    layer.triggerRepaint()
    _refresh_canvas(iface)

    return {"ok": True}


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
    layer = _require_vector_layer(args["layer_name"])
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


@registry.register(
    name="qgis_delete_layer",
    description="Delete a layer by name from the project.",
    parameters={
        "type": "object",
        "properties": {"layer_name": {"type": "string"}},
        "required": ["layer_name"],
    },
)
def _tool_delete_layer(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer = _require_layer(args["layer_name"])
    layer_name = layer.name()

    QgsProject.instance().removeMapLayer(layer.id())
    _refresh_canvas(iface)

    return {"ok": True, "layer_name": layer_name}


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
    layer = _require_vector_layer(args["layer_name"])
    layer.selectByExpression(str(args["expression"]))
    _refresh_canvas(iface)

    return {
        "ok": True,
        "layer_name": layer.name(),
        "selected": layer.selectedFeatureCount(),
    }


@registry.register(
    name="qgis_plan_and_execute",
    description=(
        "Creates a multi-step plan to achieve a complex GIS goal and executes it "
        "automatically. Use for compound tasks like 'buffer roads by 50m then "
        "intersect with buildings layer'."
    ),
    parameters={
        "type": "object",
        "properties": {
            "goal": {
                "type": "string",
                "description": "The GIS task to accomplish, in plain language.",
            },
            "context": {
                "type": "string",
                "description": "Optional extra context (layer names, CRS, constraints).",
            },
        },
        "required": ["goal"],
    },
)
def _tool_plan_and_execute(iface, args: dict[str, Any]) -> dict[str, Any]:
    goal = str(args.get("goal", "")).strip()
    context = str(args.get("context", ""))
    if not goal:
        raise ValueError("goal is required")

    from qgis.core import QgsSettings

    s = QgsSettings()
    s.beginGroup("gaia_alpha")
    url = s.value("api_endpoint", "https://api.openai.com/v1/chat/completions", str)
    api_key = s.value("api_key", "", str)
    model = s.value("model", "gpt-4o-mini", str)
    s.endGroup()

    if not url:
        raise ValueError("API endpoint not configured — open Settings to configure it")

    agent = WorkflowAgent(iface, url, api_key, model)
    return agent.run(goal, context)


@registry.register(
    name="web_search",
    description="Search the web for GIS info, definitions, or general knowledge not available in the QGIS project.",
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "max_results": {"type": "integer", "default": 5},
        },
        "required": ["query"],
    },
)
def _tool_web_search(iface, args):
    query = args["query"]
    max_results = args.get("max_results", 5)

    url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote(query)}"

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as res:
            page_html = res.read().decode("utf-8", errors="replace")
            results = []

            # Extract title text AND href from result links
            title_pattern = re.compile(
                r'<a[^>]*class="result__a"[^>]*href="([^"]*)"[^>]*>(.*?)</a>',
                re.DOTALL,
            )
            titles = [
                (m.group(2).strip(), m.group(1).strip(), m.start())
                for m in title_pattern.finditer(page_html)
            ]

            # Extract snippet descriptions
            snippet_pattern = re.compile(
                r'class="result__snippet"[^>]*>(.*?)</a>',
                re.DOTALL,
            )
            for title_html, raw_href, pos in titles[:max_results]:
                # Find next snippet after this title
                snippet = ""
                for sm in snippet_pattern.finditer(page_html):
                    if sm.start() > pos:
                        snippet = re.sub(r"<[^>]+>", " ", sm.group(1)).strip()
                        snippet = " ".join(snippet.split())[:200]
                        break

                clean_title = re.sub(r"<[^>]+>", "", title_html).strip()

                # Decode actual URL from DuckDuckGo redirect wrapper
                link = ""
                if raw_href:
                    parsed_qs = urllib.parse.parse_qs(
                        urllib.parse.urlparse(raw_href).query
                    )
                    uddg = parsed_qs.get("uddg", [])
                    link = uddg[0] if uddg else raw_href

                if clean_title:
                    results.append(
                        {"title": clean_title, "link": link, "snippet": snippet}
                    )

            return {"ok": True, "results": results}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@registry.register(
    name="qgis_execute_python_code",
    description=(
        "Execute arbitrary Python code in the QGIS PyQGIS environment. "
        "The 'iface' object is provided in the local scope. "
        "Use this tool to perform ANY operation not covered by other specific tools, "
        "including advanced styling, layouts, geometry manipulation, or UI changes. "
        "Use print() to output results or data; the printed stdout will be returned to you. "
        "Allowed modules: qgis.core, qgis.gui, qgis.analysis, processing, math, datetime. "
        "File operations, network access, and system commands are BLOCKED for security."
    ),
    parameters={
        "type": "object",
        "properties": {
            "code": {
                "type": "string",
                "description": "The PyQGIS Python script to execute. Keep under 5000 characters.",
            },
        },
        "required": ["code"],
    },
)
def _tool_execute_python_code(iface, args: dict[str, Any]) -> dict[str, Any]:
    import contextlib
    import io
    import traceback

    from .guard_rails import GuardRails, GuardRailsViolation

    code = args.get("code", "")
    if not code:
        raise ValueError("No code provided")

    if len(code) > 5000:
        raise ValueError("Code exceeds maximum length of 5000 characters")

    guard = GuardRails()
    violations = guard.validate_code(code)
    if violations:
        violation_msgs = [f"Line {v.line}: {v.message}" for v in violations]
        raise ValueError(f"Security violation detected:\n" + "\n".join(violation_msgs))

    safe_context = {
        "iface": iface,
        "QgsProject": __import__("qgis.core", fromlist=["QgsProject"]).QgsProject,
        "QgsVectorLayer": __import__(
            "qgis.core", fromlist=["QgsVectorLayer"]
        ).QgsVectorLayer,
        "QgsFeature": __import__("qgis.core", fromlist=["QgsFeature"]).QgsFeature,
        "QgsGeometry": __import__("qgis.core", fromlist=["QgsGeometry"]).QgsGeometry,
        "QgsFields": __import__("qgis.core", fromlist=["QgsFields"]).QgsFields,
        "QgsField": __import__("qgis.core", fromlist=["QgsField"]).QgsField,
        "QgsExpression": __import__(
            "qgis.core", fromlist=["QgsExpression"]
        ).QgsExpression,
        "QgsPointXY": __import__("qgis.core", fromlist=["QgsPointXY"]).QgsPointXY,
        "QgsPoint": __import__("qgis.core", fromlist=["QgsPoint"]).QgsPoint,
        "QgsRectangle": __import__("qgis.core", fromlist=["QgsRectangle"]).QgsRectangle,
        "QgsWkbTypes": __import__("qgis.core", fromlist=["QgsWkbTypes"]).QgsWkbTypes,
        "QgsSpatialIndex": __import__(
            "qgis.core", fromlist=["QgsSpatialIndex"]
        ).QgsSpatialIndex,
        "QgsFeatureRequest": __import__(
            "qgis.core", fromlist=["QgsFeatureRequest"]
        ).QgsFeatureRequest,
        "processing": __import__("qgis.core", fromlist=["processing"]).processing,
        "math": __import__("math"),
        "datetime": __import__("datetime"),
        "re": __import__("re"),
        "json": __import__("json"),
        "print": print,
        "len": len,
        "range": range,
        "str": str,
        "int": int,
        "float": float,
        "list": list,
        "dict": dict,
        "set": set,
        "tuple": tuple,
        "min": min,
        "max": max,
        "sum": sum,
        "abs": abs,
        "sorted": sorted,
        "enumerate": enumerate,
        "zip": zip,
        "map": map,
        "filter": filter,
        "any": any,
        "all": all,
    }

    safe_builtins = {
        "len": len,
        "range": range,
        "str": str,
        "int": int,
        "float": float,
        "bool": bool,
        "list": list,
        "dict": dict,
        "tuple": tuple,
        "set": set,
        "min": min,
        "max": max,
        "sum": sum,
        "abs": abs,
        "round": round,
        "sorted": sorted,
        "enumerate": enumerate,
        "zip": zip,
        "map": map,
        "filter": filter,
        "any": any,
        "all": all,
        "isinstance": isinstance,
        "type": type,
        "hasattr": hasattr,
        "getattr": getattr,
        "setattr": setattr,
        "print": print,
    }

    output = io.StringIO()
    error_output = ""

    try:
        with contextlib.redirect_stdout(output):
            exec(code, {"__builtins__": safe_builtins}, safe_context)
    except Exception:
        error_output = traceback.format_exc()

    result_stdout = output.getvalue()[:2000]

    try:
        _refresh_canvas(iface)
    except Exception:
        pass

    if error_output:
        return {"ok": False, "stdout": result_stdout, "error": error_output}

    return {"ok": True, "stdout": result_stdout}


# =====================================================================
# API Export
# =====================================================================

# Full tool list — includes qgis_execute_python_code and qgis_plan_and_execute.
# Use with capable models (GPT-4o, Claude 3.5+, etc.).
TOOLS = registry.tools

# Reduced tool list for simple / weak / local models.
# Omits tools that require the model to know PyQGIS internals:
#   • qgis_execute_python_code  — requires accurate PyQGIS knowledge
#   • qgis_plan_and_execute     — internal multi-LLM orchestration
# Everything else (styling, querying, layer ops, spatial analysis) stays.
_SIMPLE_MODE_EXCLUDED = {"qgis_execute_python_code", "qgis_plan_and_execute"}
SIMPLE_MODE_TOOLS = [
    t for t in registry.tools if t["function"]["name"] not in _SIMPLE_MODE_EXCLUDED
]


def execute_tool(name: str, arguments: dict[str, Any], iface) -> str:
    """Run a tool by name; returns a JSON string for the model (role=tool)."""
    return registry.execute(name, arguments, iface)

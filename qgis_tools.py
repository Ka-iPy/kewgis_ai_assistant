"""OpenAI-style tool definitions and QGIS-side execution (create layers, draw WKT, edit attributes)."""

from __future__ import annotations

import json
from typing import Any, Optional

from qgis.core import (
    Qgis,
    QgsFeature,
    QgsField,
    QgsGeometry,
    QgsMapLayer,
    QgsProject,
    QgsSingleSymbolRenderer,
    QgsSymbol,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QVariant
from qgis.PyQt.QtGui import QColor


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
        except Exception as e:  # noqa: BLE001
            return False, f"Revert failed: {str(e)}"
        finally:
            self._is_undoing = False


_tracker = ActionTracker()

# JSON Schema function specs for OpenAI-compatible chat/completions `tools` array.
TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "qgis_create_memory_layer",
            "description": (
                "Create a new temporary in-memory vector layer, add it to the project, "
                "and optionally make it the active layer. Prefer this for new drawings "
                "unless the user explicitly asked to modify an existing file-backed layer. "
                "WKT you add later must use the same CRS as crs_authid."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "Layer name shown in the legend.",
                    },
                    "geometry_type": {
                        "type": "string",
                        "enum": [
                            "point",
                            "line",
                            "polygon",
                            "multipoint",
                            "multiline",
                            "multipolygon",
                        ],
                    },
                    "crs_authid": {
                        "type": "string",
                        "description": "CRS auth id, e.g. EPSG:4326. If omitted, uses the map canvas CRS.",
                    },
                    "fields": {
                        "type": "array",
                        "description": "Optional non-geometry fields to create on the layer.",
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
                        "description": "If true, set this layer as the active layer.",
                    },
                },
                "required": ["name", "geometry_type"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "qgis_add_wkt_features",
            "description": (
                "Add one or more features from WKT geometry strings to a vector layer. "
                "Geometry type must match the layer (e.g. POINT WKT for point layers). "
                "For file-backed layers, changes are committed; on failure the edit is rolled back."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "layer_name": {
                        "type": "string",
                        "description": "Legend name of the target layer.",
                    },
                    "features": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "wkt": {"type": "string"},
                                "attributes": {
                                    "type": "object",
                                    "description": "Field name to value map; optional.",
                                    "additionalProperties": True,
                                },
                            },
                            "required": ["wkt"],
                        },
                    },
                },
                "required": ["layer_name", "features"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "qgis_update_feature_attributes",
            "description": (
                "Update attribute values on an existing feature by its feature id (FID). "
                "Use feature ids from prior context or from qgis_add_wkt_features results when available."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "layer_name": {"type": "string"},
                    "feature_id": {"type": "integer"},
                    "attributes": {
                        "type": "object",
                        "additionalProperties": True,
                        "description": "Field name to new value.",
                    },
                },
                "required": ["layer_name", "feature_id", "attributes"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "qgis_set_vector_layer_color",
            "description": "Change the default rendering color of an entire vector layer.",
            "parameters": {
                "type": "object",
                "properties": {
                    "layer_name": {
                        "type": "string",
                        "description": "Name of the vector layer.",
                    },
                    "color": {
                        "type": "string",
                        "description": "Color name (e.g. 'yellow', 'red') or Hex code (e.g. '#FFFF00').",
                    },
                },
                "required": ["layer_name", "color"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "qgis_set_active_layer",
            "description": "Set the active layer by its legend name (first match wins).",
            "parameters": {
                "type": "object",
                "properties": {"layer_name": {"type": "string"}},
                "required": ["layer_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "qgis_refresh_map",
            "description": "Redraw the map canvas after geometry or style changes.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "qgis_revert_last_action",
            "description": (
                "Revert the last GIS action performed by the AI assistant. "
                "Use this when the user wants to undo a recent change. "
                "Each call reverts one action, starting from the most recent."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
]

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


def _iface_canvas_crs_authid(iface) -> str:
    canvas = iface.mapCanvas()
    if canvas is None:
        return "EPSG:4326"
    crs = canvas.mapSettings().destinationCrs()
    return crs.authid() or "EPSG:4326"


def _find_vector_layer(layer_name: str) -> Optional[QgsVectorLayer]:
    layers = QgsProject.instance().mapLayersByName(layer_name)
    for lyr in layers:
        if isinstance(lyr, QgsVectorLayer) and lyr.type() == QgsMapLayer.VectorLayer:
            return lyr
    return None


def _field_type(qt: str) -> int:
    v = _QVARIANT.get(qt)
    if v is None:
        raise ValueError(f"Unknown field type: {qt}")
    return v


def _tool_create_memory_layer(iface, args: dict[str, Any]) -> dict[str, Any]:
    name = str(args["name"]).strip()
    gtype = str(args["geometry_type"]).lower().strip()
    if gtype not in _GEOM_URI:
        return {"ok": False, "error": f"Invalid geometry_type: {gtype}"}

    crs = (args.get("crs_authid") or "").strip() or _iface_canvas_crs_authid(iface)
    uri = f"{_GEOM_URI[gtype]}?crs={crs}"

    layer = QgsVectorLayer(uri, name, "memory")
    if not layer.isValid():
        return {"ok": False, "error": f"Could not create memory layer with URI {uri!r}"}

    fields_spec = args.get("fields") or []
    if fields_spec:
        qfields = []
        for f in fields_spec:
            fn = str(f["name"])
            ft = str(f["type"]).lower()
            qfields.append(QgsField(fn, _field_type(ft)))
        layer.dataProvider().addAttributes(qfields)
        layer.updateFields()

    QgsProject.instance().addMapLayer(layer)

    if args.get("make_active") and iface is not None:
        iface.setActiveLayer(layer)
        c = iface.mapCanvas()
        if c is not None:
            c.refresh()

    return {
        "ok": True,
        "layer_name": layer.name(),
        "crs_authid": crs,
        "geometry_type": gtype,
        "fields": [f.name() for f in layer.fields()],
    }


def _add_features_core(
    layer: QgsVectorLayer, features_spec: list[dict[str, Any]]
) -> dict[str, Any]:
    feats: list[QgsFeature] = []
    for spec in features_spec:
        wkt = str(spec["wkt"]).strip()
        geom = QgsGeometry.fromWkt(wkt)
        if geom.isNull() or geom.isEmpty():
            return {"ok": False, "error": f"Invalid or empty WKT: {wkt[:200]}"}

        feat = QgsFeature(layer.fields())
        feat.setGeometry(geom)
        attrs = spec.get("attributes") or {}
        if isinstance(attrs, dict):
            for key, val in attrs.items():
                idx = layer.fields().indexFromName(str(key))
                if idx < 0:
                    return {
                        "ok": False,
                        "error": f"Unknown field {key!r} on layer {layer.name()!r}",
                    }
                feat.setAttribute(idx, val)
        feats.append(feat)

    provider = layer.dataProvider()
    is_memory = provider.name() == "memory"

    if is_memory:
        if not provider.addFeatures(feats):
            return {"ok": False, "error": "addFeatures failed on memory layer"}
        layer.updateExtents()
        layer.triggerRepaint()
        ids = [f.id() for f in feats]
        return {"ok": True, "added": len(feats), "feature_ids": ids}

    if not layer.isEditable():
        if not layer.startEditing():
            return {"ok": False, "error": "Could not start editing on layer"}

    added_ids: list[int] = []
    try:
        for feat in feats:
            if not layer.addFeature(feat):
                layer.rollBack()
                return {
                    "ok": False,
                    "error": "addFeature rejected (geometry/type mismatch or read-only?)",
                }
            added_ids.append(feat.id())
        if not layer.commitChanges():
            err = layer.commitError() or "commitChanges failed"
            layer.rollBack()
            return {"ok": False, "error": err}
    except Exception as e:  # noqa: BLE001
        if layer.isEditable():
            layer.rollBack()
        return {"ok": False, "error": str(e)}

    layer.updateExtents()
    layer.triggerRepaint()
    return {"ok": True, "added": len(feats), "feature_ids": added_ids}


def _tool_add_wkt_features(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer_name = str(args["layer_name"])
    layer = _find_vector_layer(layer_name)
    if layer is None:
        return {"ok": False, "error": f"Vector layer not found: {layer_name!r}"}

    features_spec = args.get("features") or []
    if not isinstance(features_spec, list) or not features_spec:
        return {"ok": False, "error": "features must be a non-empty array"}

    result = _add_features_core(layer, features_spec)
    if result.get("ok") and "feature_ids" in result:
        _tracker.push(_revert_delete_features, layer_name, result["feature_ids"])
    if result.get("ok") and iface is not None:
        c = iface.mapCanvas()
        if c is not None:
            c.refresh()
    return result


def _tool_update_feature_attributes(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer_name = str(args["layer_name"])
    layer = _find_vector_layer(layer_name)
    if layer is None:
        return {"ok": False, "error": f"Vector layer not found: {layer_name!r}"}

    fid = int(args["feature_id"])
    attrs = args.get("attributes") or {}
    if not isinstance(attrs, dict) or not attrs:
        return {"ok": False, "error": "attributes must be a non-empty object"}

    provider = layer.dataProvider()
    is_memory = provider.name() == "memory"

    if is_memory:
        if not layer.startEditing():
            return {"ok": False, "error": "Could not start editing memory layer"}
        for key, val in attrs.items():
            idx = layer.fields().indexFromName(str(key))
            if idx < 0:
                layer.rollBack()
                return {"ok": False, "error": f"Unknown field {key!r}"}
            if not layer.changeAttributeValue(fid, idx, val):
                layer.rollBack()
                return {
                    "ok": False,
                    "error": f"changeAttributeValue failed for FID {fid}, field {key!r}",
                }
        if not layer.commitChanges():
            err = layer.commitError() or "commit failed"
            layer.rollBack()
            return {"ok": False, "error": err}
    else:
        if not layer.startEditing():
            return {"ok": False, "error": "Could not start editing layer"}
        for key, val in attrs.items():
            idx = layer.fields().indexFromName(str(key))
            if idx < 0:
                layer.rollBack()
                return {"ok": False, "error": f"Unknown field {key!r}"}
            if not layer.changeAttributeValue(fid, idx, val):
                layer.rollBack()
                return {
                    "ok": False,
                    "error": f"changeAttributeValue failed for FID {fid}",
                }
        if not layer.commitChanges():
            err = layer.commitError() or "commit failed"
            layer.rollBack()
            return {"ok": False, "error": err}

    layer.triggerRepaint()
    if iface is not None:
        c = iface.mapCanvas()
        if c is not None:
            c.refresh()
    return {
        "ok": True,
        "layer_name": layer.name(),
        "feature_id": fid,
        "updated_fields": list(attrs.keys()),
    }


def _tool_set_layer_color(iface, args: dict[str, Any]) -> dict[str, Any]:
    layer_name = str(args["layer_name"])
    color_name = str(args["color"])

    layer = _find_vector_layer(layer_name)
    if layer is None:
        return {"ok": False, "error": f"Vector layer not found: {layer_name!r}"}

    color = QColor(color_name)
    if not color.isValid():
        return {"ok": False, "error": f"Invalid color name or hex code: {color_name!r}"}

    prev_color = "#000000"
    symbol = layer.renderer().symbol()
    if symbol is not None:
        prev_color = symbol.color().name()

    new_symbol = QgsSymbol.defaultSymbol(layer.geometryType())
    if new_symbol is None:
        return {
            "ok": False,
            "error": "Could not generate a default symbol for this layer.",
        }

    new_symbol.setColor(color)
    renderer = QgsSingleSymbolRenderer(new_symbol)
    layer.setRenderer(renderer)
    layer.triggerRepaint()

    _tracker.push(_revert_set_color, layer_name, prev_color)

    if iface is not None:
        c = iface.mapCanvas()
        if c is not None:
            c.refresh()

    return {"ok": True, "layer_name": layer_name, "color": color.name()}


def _tool_set_active_layer(iface, args: dict[str, Any]) -> dict[str, Any]:
    if iface is None:
        return {"ok": False, "error": "iface not available"}
    layer_name = str(args["layer_name"])
    layer = _find_vector_layer(layer_name)
    if layer is None:
        return {"ok": False, "error": f"Vector layer not found: {layer_name!r}"}
    iface.setActiveLayer(layer)
    return {"ok": True, "active_layer": layer.name()}


def _tool_refresh_map(iface, _args: dict[str, Any]) -> dict[str, Any]:
    if iface is None:
        return {"ok": False, "error": "iface not available"}
    c = iface.mapCanvas()
    if c is not None:
        c.refresh()
    return {"ok": True}


def _revert_set_color(layer_name: str, prev_color: str) -> None:
    layer = _find_vector_layer(layer_name)
    if layer is None:
        return
    color = QColor(prev_color)
    if color.isValid():
        symbol = layer.renderer().symbol()
        if symbol is not None:
            symbol.setColor(color)
            layer.triggerRepaint()


def _revert_delete_features(layer_name: str, feature_ids: list[int]) -> None:
    layer = _find_vector_layer(layer_name)
    if layer is None:
        return
    provider = layer.dataProvider()
    if provider.name() != "memory":
        if layer.startEditing():
            provider.deleteFeatures(feature_ids)
            layer.commitChanges()
    else:
        provider.deleteFeatures(feature_ids)
    layer.triggerRepaint()


def _revert_delete_layer(layer_name: str) -> None:
    layers = _find_vector_layer(layer_name)
    if layers is not None:
        layers_id = layers.id()
        if layers_id in list(QgsProject.instance().mapLayers().keys()):
            try:
                layers.startEditing()
                provider = layers.dataProvider()
                all_ids = [f.id() for f in layers.getFeatures()]
                if all_ids:
                    provider.deleteFeatures(all_ids)
                layers.commitChanges()
            except Exception:  # noqa: BLE001
                pass
            finally:
                try:
                    layers.updateExtents()
                except Exception:  # noqa: BLE001
                    pass


def _tool_revert_last_action(iface, _args: dict[str, Any]) -> dict[str, Any]:
    success, message = _tracker.pop_and_undo()
    if success and iface is not None:
        c = iface.mapCanvas()
        if c is not None:
            c.refresh()
    return {"ok": success, "message": message}


def execute_tool(name: str, arguments: dict[str, Any], iface) -> str:
    """Run a tool by name; returns JSON string for the model (role=tool)."""
    try:
        if name == "qgis_create_memory_layer":
            out = _tool_create_memory_layer(iface, arguments)
        elif name == "qgis_add_wkt_features":
            out = _tool_add_wkt_features(iface, arguments)
        elif name == "qgis_update_feature_attributes":
            out = _tool_update_feature_attributes(iface, arguments)
        elif name == "qgis_set_vector_layer_color":
            out = _tool_set_layer_color(iface, arguments)
        elif name == "qgis_set_active_layer":
            out = _tool_set_active_layer(iface, arguments)
        elif name == "qgis_refresh_map":
            out = _tool_refresh_map(iface, arguments)
        elif name == "qgis_revert_last_action":
            out = _tool_revert_last_action(iface, arguments)
        else:
            out = {"ok": False, "error": f"Unknown tool: {name}"}
    except Exception as e:  # noqa: BLE001
        out = {"ok": False, "error": str(e)}
    return json.dumps(out, ensure_ascii=False)

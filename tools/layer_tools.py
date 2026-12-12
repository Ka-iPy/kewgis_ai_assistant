"""Layer management AI tools — create, add, edit, list, zoom, visibility, delete."""

from __future__ import annotations

from typing import Any

from qgis.core import (
    QgsFeature,
    QgsField,
    QgsGeometry,
    QgsMapLayer,
    QgsProject,
    QgsSingleSymbolRenderer,
    QgsSymbol,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QVariant
from qgis.PyQt.QtGui import QColor

from .helpers import (
    GEOM_URI,
    QVARIANT,
    coerce_bool,
    iface_canvas_crs_authid,
    refresh_canvas,
    require_layer,
    require_vector_layer,
    revert_add_features,
    apply_renderer,
    feature_signature,
)
from .registry import registry
from .state import tracker


# ── qgis_create_memory_layer ──────────────────────────────────────────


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
            "geometry_type": {"type": "string", "enum": list(GEOM_URI.keys())},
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
    if gtype not in GEOM_URI:
        raise ValueError(f"Invalid geometry_type: {gtype}")

    crs = (args.get("crs_authid") or "").strip() or iface_canvas_crs_authid(iface)
    uri = f"{GEOM_URI[gtype]}?crs={crs}"

    layer = QgsVectorLayer(uri, name, "memory")
    if not layer.isValid():
        raise ValueError(f"Could not create memory layer with URI {uri!r}")

    if fields_spec := args.get("fields"):
        qfields = [
            QgsField(str(f["name"]), QVARIANT[str(f["type"]).lower()])
            for f in fields_spec
        ]
        layer.dataProvider().addAttributes(qfields)
        layer.updateFields()

    QgsProject.instance().addMapLayer(layer)

    if coerce_bool(args.get("make_active")) and iface is not None:
        iface.setActiveLayer(layer)

    refresh_canvas(iface)

    return {
        "ok": True,
        "layer_name": layer.name(),
        "layer_id": layer.id(),
        "crs_authid": crs,
        "geometry_type": gtype,
        "fields": [f.name() for f in layer.fields()],
    }


# ── qgis_add_wkt_features ────────────────────────────────────────────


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
    layer = require_vector_layer(args["layer_name"])
    features_spec = args.get("features", [])
    if not features_spec:
        raise ValueError("features must be a non-empty array")

    feats: list[QgsFeature] = []
    for spec in features_spec:
        wkt = str(spec["wkt"]).strip()
        geom = QgsGeometry.fromWkt(wkt)
        if geom.isNull() or geom.isEmpty():
            raise ValueError(f"Invalid or empty WKT: {wkt[:200]}")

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

    from uuid import uuid4
    from ..vector_edits import edit_layer
    from .run_context import is_cancel_requested

    pending = layer.isEditable()
    committed_ids = []
    command = f"Gaia: add {len(feats)} features ({uuid4().hex[:8]})"

    def remember_ids(layer_id, added):
        if layer_id == layer.id():
            committed_ids.extend(f.id() for f in added)

    if not pending:
        layer.committedFeaturesAdded.connect(remember_ids)
    try:
        with edit_layer(layer, command, is_cancel_requested):
            for feat in feats:
                if not layer.addFeature(feat):
                    raise ValueError("Layer rejected a feature")
    finally:
        if not pending:
            layer.committedFeaturesAdded.disconnect(remember_ids)

    ids = [f.id() for f in feats] if pending else committed_ids
    layer.updateExtents()
    layer.triggerRepaint()
    refresh_canvas(iface)
    result = {"ok": True, "added": len(feats), "feature_ids": ids,
              "layer_id": layer.id(), "pending": pending}
    if len(set(ids)) != len(feats) or not all(layer.getFeature(i).isValid() for i in ids):
        tracker.clear()
        result["warning"] = "Provider did not return verifiable IDs. Gaia undo unavailable."
        return result
    signatures = {fid: feature_signature(layer.getFeature(fid)) for fid in ids}
    tracker.push(f"addition of {len(feats)} features to {layer.name()}",
                 revert_add_features, layer.id(), signatures, command if pending else None)
    return result


# ── qgis_update_feature_attributes ───────────────────────────────────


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
    layer = require_vector_layer(args["layer_name"])
    fid = int(args["feature_id"])
    attrs = args.get("attributes", {})

    if not attrs:
        raise ValueError("attributes must be a non-empty object")

    from ..vector_edits import edit_layer, write_value
    from .run_context import is_cancel_requested
    if not layer.getFeature(fid).isValid():
        raise ValueError(f"Unknown feature {fid}")
    with edit_layer(layer, "Gaia: update attributes", is_cancel_requested):
        for key, val in attrs.items():
            idx = layer.fields().indexFromName(str(key))
            if idx < 0:
                raise ValueError(f"Unknown field {key!r}")
            write_value(layer, fid, idx, val)

    layer.triggerRepaint()
    refresh_canvas(iface)

    return {
        "ok": True,
        "layer_name": layer.name(),
        "feature_id": fid,
        "updated_fields": list(attrs.keys()),
    }


# ── qgis_set_vector_layer_color ──────────────────────────────────────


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
    layer = require_vector_layer(args["layer_name"])
    color = QColor(str(args["color"]))

    if not color.isValid():
        raise ValueError(f"Invalid color name or hex code: {args['color']!r}")


    new_symbol = QgsSymbol.defaultSymbol(layer.geometryType())
    if new_symbol is None:
        raise ValueError("Could not generate a default symbol for this layer.")

    new_symbol.setColor(color)
    apply_renderer(layer, QgsSingleSymbolRenderer(new_symbol))
    layer.triggerRepaint()

    refresh_canvas(iface)

    return {"ok": True, "layer_name": layer.name(), "color": color.name()}


# ── qgis_set_active_layer ────────────────────────────────────────────


@registry.register(
    name="qgis_set_active_layer",
    description="Set the active layer by its exact ID or unambiguous legend name.",
    parameters={
        "type": "object",
        "properties": {"layer_name": {"type": "string"}},
        "required": ["layer_name"],
    },
)
def _tool_set_active_layer(iface, args: dict[str, Any]) -> dict[str, Any]:
    if iface is None:
        raise ValueError("iface not available")
    layer = require_layer(args["layer_name"])
    iface.setActiveLayer(layer)
    return {"ok": True, "active_layer": layer.name()}


# ── qgis_refresh_map ─────────────────────────────────────────────────


@registry.register(
    name="qgis_refresh_map",
    description="Redraw the map canvas after geometry or style changes.",
    parameters={"type": "object", "properties": {}},
)
def _tool_refresh_map(iface, _args: dict[str, Any]) -> dict[str, Any]:
    refresh_canvas(iface)
    return {"ok": True}


# ── qgis_revert_last_action ──────────────────────────────────────────


@registry.register(
    name="qgis_revert_last_action",
    description="Revert the last GIS action performed by the AI assistant.",
    parameters={"type": "object", "properties": {}},
)
def _tool_revert_last_action(iface, _args: dict[str, Any]) -> dict[str, Any]:
    success, message = tracker.pop_and_undo()
    if success:
        refresh_canvas(iface)
    return {"ok": success, "message": message}


# ── qgis_list_layers ─────────────────────────────────────────────────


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
            "layer_id": layer.id(),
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

    return {"ok": True, "layers": layers_out, "count": len(layers_out), "undo_available": tracker.latest}


# ── qgis_get_layer_info ──────────────────────────────────────────────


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

    layer = require_layer(args["layer_name"])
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


# ── qgis_zoom_to_layer ───────────────────────────────────────────────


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
    layer = require_layer(args["layer_name"])
    iface.setActiveLayer(layer)
    iface.zoomToActiveLayer()
    return {"ok": True, "layer_name": layer.name()}


# ── qgis_set_layer_visibility ────────────────────────────────────────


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
    layer = require_layer(args["layer_name"])
    visible = coerce_bool(args["visible"])

    tree_root = QgsProject.instance().layerTreeRoot()
    if tree_root is None:
        raise ValueError("Layer tree not available")
    node = tree_root.findLayer(layer.id())
    if node is None:
        raise ValueError(f"Layer '{layer.name()}' not found in layer tree")

    node.setItemVisibilityChecked(visible)
    refresh_canvas(iface)
    return {"ok": True, "layer_name": layer.name(), "visible": visible}


# ── qgis_get_features ────────────────────────────────────────────────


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

    layer = require_vector_layer(args["layer_name"])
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


# ── qgis_delete_layer ────────────────────────────────────────────────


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
    layer = require_layer(args["layer_name"])
    layer_name = layer.name()

    if isinstance(layer, QgsVectorLayer) and layer.isEditable():
        raise ValueError("Finish editing before removing this layer")
    project = QgsProject.instance()
    key = layer.id()
    project.removeMapLayer(key)
    if project.mapLayer(key) is not None:
        raise ValueError("Could not remove the layer")
    refresh_canvas(iface)

    return {"ok": True, "layer_name": layer_name}


# ── qgis_add_layer_from_file ─────────────────────────────────────────


@registry.register(
    name="qgis_add_layer_from_file",
    description=(
        "Load a vector or raster layer from a file path and add it to the project. "
        "Supported formats include Shapefile, GeoPackage, GeoJSON, GeoTIFF, etc."
    ),
    parameters={
        "type": "object",
        "properties": {
            "file_path": {
                "type": "string",
                "description": "Absolute path to the file (e.g. '/data/parcels.shp').",
            },
            "layer_name": {
                "type": "string",
                "description": "Optional display name. Defaults to the filename.",
            },
            "layer_type": {
                "type": "string",
                "enum": ["vector", "raster", "auto"],
                "description": "Force vector/raster or auto-detect (default: auto).",
            },
        },
        "required": ["file_path"],
    },
)
def _tool_add_layer_from_file(iface, args: dict[str, Any]) -> dict[str, Any]:
    import os

    from qgis.core import QgsRasterLayer

    file_path = str(args["file_path"]).strip()
    if not os.path.isfile(file_path):
        raise ValueError(f"File not found: {file_path!r}")

    display_name = str(
        args.get("layer_name") or os.path.splitext(os.path.basename(file_path))[0]
    )
    layer_type = str(args.get("layer_type", "auto")).lower()

    layer = None

    if layer_type in ("vector", "auto"):
        layer = QgsVectorLayer(file_path, display_name, "ogr")
        if layer.isValid():
            QgsProject.instance().addMapLayer(layer)
            refresh_canvas(iface)
            return {
                "ok": True,
                "layer_name": layer.name(),
                "type": "vector",
                "features": layer.featureCount(),
                "crs": layer.crs().authid(),
            }
        if layer_type == "vector":
            raise ValueError(f"Could not load vector layer from {file_path!r}")

    if layer_type in ("raster", "auto"):
        layer = QgsRasterLayer(file_path, display_name)
        if layer.isValid():
            QgsProject.instance().addMapLayer(layer)
            refresh_canvas(iface)
            return {
                "ok": True,
                "layer_name": layer.name(),
                "type": "raster",
                "crs": layer.crs().authid(),
            }
        if layer_type == "raster":
            raise ValueError(f"Could not load raster layer from {file_path!r}")

    raise ValueError(
        f"Could not load {file_path!r} as either vector or raster layer."
    )


# ── qgis_save_project ────────────────────────────────────────────────


@registry.register(
    name="qgis_save_project",
    description=(
        "Save the current QGIS project. If the project has never been saved, "
        "you must provide a file_path. Otherwise it saves to the existing path."
    ),
    parameters={
        "type": "object",
        "properties": {
            "file_path": {
                "type": "string",
                "description": "Optional path to save to (e.g. '/data/my_project.qgz').",
            },
        },
    },
)
def _tool_save_project(iface, args: dict[str, Any]) -> dict[str, Any]:
    project = QgsProject.instance()
    file_path = str(args.get("file_path", "")).strip()

    if file_path:
        ok = project.write(file_path)
    else:
        if not project.fileName():
            raise ValueError(
                "Project has never been saved. Please provide a file_path."
            )
        ok = project.write()

    if not ok:
        raise ValueError("Failed to save project.")

    return {"ok": True, "path": project.fileName()}


# ── qgis_set_map_extent ──────────────────────────────────────────────


@registry.register(
    name="qgis_set_map_extent",
    description=(
        "Set the map canvas extent (visible area) to specific coordinates. "
        "Optionally specify a CRS for the coordinates (defaults to project CRS)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "xmin": {"type": "number"},
            "ymin": {"type": "number"},
            "xmax": {"type": "number"},
            "ymax": {"type": "number"},
            "crs": {
                "type": "string",
                "description": "CRS of the extent coords, e.g. 'EPSG:4326'. Default: project CRS.",
            },
        },
        "required": ["xmin", "ymin", "xmax", "ymax"],
    },
)
def _tool_set_map_extent(iface, args: dict[str, Any]) -> dict[str, Any]:
    from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsRectangle

    if iface is None:
        raise ValueError("iface not available")

    xmin = float(args["xmin"])
    ymin = float(args["ymin"])
    xmax = float(args["xmax"])
    ymax = float(args["ymax"])

    rect = QgsRectangle(xmin, ymin, xmax, ymax)

    crs_str = str(args.get("crs", "")).strip()
    if crs_str:
        src_crs = QgsCoordinateReferenceSystem(crs_str)
        dst_crs = iface.mapCanvas().mapSettings().destinationCrs()
        if src_crs.isValid() and src_crs != dst_crs:
            xform = QgsCoordinateTransform(src_crs, dst_crs, QgsProject.instance())
            rect = xform.transformBoundingBox(rect)

    iface.mapCanvas().setExtent(rect)
    refresh_canvas(iface)

    return {"ok": True, "extent": {"xmin": xmin, "ymin": ymin, "xmax": xmax, "ymax": ymax}}

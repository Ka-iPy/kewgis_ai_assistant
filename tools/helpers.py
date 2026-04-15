"""Core GIS helpers, lookup dicts, and undo/revert implementations shared by tool modules."""

from __future__ import annotations

from typing import Any

from qgis.core import (
    QgsFeature,
    QgsField,
    QgsGeometry,
    QgsMapLayer,
    QgsProject,
    QgsSymbol,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QVariant
from qgis.PyQt.QtGui import QColor


# =====================================================================
# Geometry / field-type dicts
# =====================================================================

GEOM_URI = {
    "point": "Point",
    "line": "LineString",
    "polygon": "Polygon",
    "multipoint": "MultiPoint",
    "multiline": "MultiLineString",
    "multipolygon": "MultiPolygon",
}

QVARIANT = {
    "string": QVariant.String,
    "integer": QVariant.Int,
    "double": QVariant.Double,
    "boolean": QVariant.Bool,
}


# =====================================================================
# Canvas / layer lookups
# =====================================================================


def refresh_canvas(iface) -> None:
    """Safely refreshes the map canvas."""
    if iface is not None:
        c = iface.mapCanvas()
        if c is not None:
            c.refresh()


def iface_canvas_crs_authid(iface) -> str:
    if iface is None or iface.mapCanvas() is None:
        return "EPSG:4326"
    return iface.mapCanvas().mapSettings().destinationCrs().authid() or "EPSG:4326"


def require_layer(layer_name: str) -> QgsMapLayer:
    """Finds a layer by name (case-insensitive) or raises a clean ValueError."""
    if not layer_name:
        raise ValueError("layer_name is required")
    target = layer_name.lower().strip()
    for layer in QgsProject.instance().mapLayers().values():
        if layer.name().lower() == target:
            return layer
    raise ValueError(f"Layer not found: {layer_name!r}")


def require_vector_layer(layer_name: str) -> QgsVectorLayer:
    """Finds a vector layer by name or raises a clean ValueError."""
    layer = require_layer(layer_name)
    if layer.type() != QgsMapLayer.VectorLayer:
        raise ValueError(f"Layer {layer_name!r} is not a vector layer")
    return layer  # type: ignore


def coerce_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.lower() in ("true", "1", "yes", "on")
    return bool(val)


# =====================================================================
# Undo / Revert helpers
# =====================================================================


def revert_set_color(layer_name: str, prev_color: str) -> None:
    try:
        layer = require_vector_layer(layer_name)
        color = QColor(prev_color)
        if color.isValid() and layer.renderer().symbol() is not None:
            layer.renderer().symbol().setColor(color)
            layer.triggerRepaint()
    except ValueError:
        pass


def revert_add_features(layer_name: str, feature_data: list[dict[str, Any]]) -> None:
    """Re-add serialised features to a layer (true undo for add-WKT)."""
    try:
        layer = require_vector_layer(layer_name)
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
    except Exception:
        pass


def revert_delete_features(layer_name: str, feature_ids: list[int]) -> None:
    """Delete features by ID (used to undo an import of external features)."""
    try:
        layer = require_vector_layer(layer_name)
        if layer.startEditing():
            layer.deleteFeatures(feature_ids)
            layer.commitChanges()
        layer.triggerRepaint()
    except ValueError:
        pass


def revert_renderer(layer_name: str, saved_renderer: Any) -> None:
    try:
        layer = require_vector_layer(layer_name)
        layer.setRenderer(saved_renderer)
        layer.triggerRepaint()
    except ValueError:
        pass

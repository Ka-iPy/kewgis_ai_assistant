"""Core GIS helpers, lookup dicts, and undo/revert implementations shared by tool modules."""

from __future__ import annotations

from .background import background_io

import json
import tempfile
import urllib.parse
import urllib.request
from typing import Any, Optional

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsGeometry,
    QgsMapLayer,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QVariant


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
    """An exact layer ID is unambiguous even when display names collide."""
    target = str(layer_name or "").strip()
    if not target:
        raise ValueError("layer_name is required")
    layers = QgsProject.instance().mapLayers()
    if target in layers:
        return layers[target]
    matches = [l for l in layers.values() if l.name().strip().casefold() == target.casefold()]
    if len(matches) > 1:
        ids = ", ".join(layer.id() for layer in matches)
        raise ValueError(f"Ambiguous layer {target!r}. Specify a layer ID from {ids}")
    if not matches:
        raise ValueError(f"Layer not found: {target!r}")
    return matches[0]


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


def feature_signature(feature):
    if not feature.isValid():
        raise ValueError("Feature is no longer present")
    return bytes(feature.geometry().asWkb()), feature.attributes()


def revert_add_features(layer_id, signatures, command=None):
    """Undo a pending command or delete the exact unchanged committed rows."""
    from ..vector_edits import edit_layer
    layer = QgsProject.instance().mapLayer(layer_id)
    if layer is None:
        raise ValueError("Original layer is no longer in the project")
    for fid, expected in signatures.items():
        if feature_signature(layer.getFeature(fid)) != expected:
            raise ValueError(f"Feature {fid} has changed since insertion")
    if command is not None:
        stack = layer.undoStack()
        if not layer.isEditable() or not stack.canUndo() or stack.undoText() != command:
            raise ValueError("The original command is no longer the latest pending edit")
        stack.undo()
    else:
        if layer.isEditable():
            raise ValueError("Finish the current edit session before undoing committed additions")
        with edit_layer(layer, "Gaia: revert feature additions"):
            if not layer.deleteFeatures(list(signatures)):
                raise ValueError("Could not delete all added features")
    if any(layer.getFeature(fid).isValid() for fid in signatures):
        raise ValueError("Undo could not be verified")
    layer.updateExtents()
    layer.triggerRepaint()


def _renderer_xml(renderer):
    from qgis.PyQt.QtXml import QDomDocument
    from qgis.core import QgsReadWriteContext
    doc = QDomDocument("style")
    doc.appendChild(renderer.save(doc, QgsReadWriteContext()))
    return doc.toString()


def revert_renderers(saved):
    project = QgsProject.instance()
    layers = []
    for key, previous, expected in saved:
        layer = project.mapLayer(key)
        if layer is None or not layer.renderer():
            raise ValueError("A styled layer is no longer in the project")
        if _renderer_xml(layer.renderer()) != expected:
            raise ValueError(f"The style on {layer.name()} was changed after Gaia applied it")
        layers.append((layer, previous))
    for layer, previous in layers:
        layer.setRenderer(previous.clone())
        layer.triggerRepaint()


def apply_renderers(changes, label):
    from .state import tracker
    if not changes:
        return
    if len({layer.id() for layer, _ in changes}) != len(changes):
        raise ValueError("Each layer may be styled only once per operation")
    if any(not layer.renderer() for layer, _ in changes):
        raise ValueError("A vector layer has no current renderer")
    saved = [(layer.id(), layer.renderer().clone(), _renderer_xml(renderer))
             for layer, renderer in changes]
    for layer, renderer in changes:
        layer.setRenderer(renderer)
        layer.triggerRepaint()
    tracker.push(label, revert_renderers, saved)


def apply_renderer(layer, renderer):
    apply_renderers([(layer, renderer)], f"style on {layer.name()}")


# =====================================================================
# HTTP / network helpers  (shared by geo_api_tools)
# =====================================================================

_HTTP_UA = "GAIA-alpha/0.2 (QGIS plugin; geospatial API client)"


@background_io
def http_get_json(
    url: str,
    headers: Optional[dict[str, str]] = None,
    timeout: int = 30,
) -> Any:
    """GET *url* and return parsed JSON.  Raises on HTTP/network errors."""
    req = urllib.request.Request(url, headers={"User-Agent": _HTTP_UA})
    if headers:
        for k, v in headers.items():
            req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


@background_io
def http_get_bytes(
    url: str,
    headers: Optional[dict[str, str]] = None,
    timeout: int = 60,
) -> bytes:
    """GET *url* and return raw bytes (for GeoTIFF / binary downloads)."""
    req = urllib.request.Request(url, headers={"User-Agent": _HTTP_UA})
    if headers:
        for k, v in headers.items():
            req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


@background_io
def http_post_form(
    url: str,
    data: dict[str, str],
    headers: Optional[dict[str, str]] = None,
    timeout: int = 30,
) -> Any:
    """POST form-encoded *data* to *url* and return parsed JSON."""
    body = urllib.parse.urlencode(data).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"User-Agent": _HTTP_UA, "Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    if headers:
        for k, v in headers.items():
            req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


@background_io
def http_post_json(
    url: str,
    payload: dict[str, Any],
    headers: Optional[dict[str, str]] = None,
    timeout: int = 60,
) -> bytes:
    """POST JSON *payload* to *url* and return raw response bytes."""
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "User-Agent": _HTTP_UA,
            "Content-Type": "application/json",
            "Accept": "*/*",
        },
        method="POST",
    )
    if headers:
        for k, v in headers.items():
            req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def get_api_key(key_name: str) -> str:
    """Read an API key from QgsSettings under the ``gaia_alpha`` group.

    Returns an empty string if the key is not set.
    """
    from qgis.core import QgsSettings

    s = QgsSettings()
    s.beginGroup("gaia_alpha")
    val = s.value(key_name, "", str)
    s.endGroup()
    return val.strip() if isinstance(val, str) else ""


# =====================================================================
# GeoJSON → QGIS memory layer
# =====================================================================


def _geojson_geom_to_qgs(geom_dict: dict[str, Any]) -> Optional[QgsGeometry]:
    """Convert a GeoJSON geometry dict to a QgsGeometry, or None on failure."""
    try:
        geom_json = json.dumps(geom_dict)
        g = QgsGeometry.fromWkt(QgsGeometry.fromWkt("POINT(0 0)").asWkt())  # throwaway
        g = QgsGeometry()
        # QgsGeometry can parse GeoJSON via ogr
        from osgeo import ogr

        ogr_geom = ogr.CreateGeometryFromJson(geom_json)
        if ogr_geom:
            g = QgsGeometry.fromWkt(ogr_geom.ExportToWkt())
            return g if not g.isNull() else None
    except Exception:
        pass
    # Fallback: manual conversion for common types
    gtype = geom_dict.get("type", "")
    coords = geom_dict.get("coordinates", [])
    try:
        if gtype == "Point" and len(coords) >= 2:
            return QgsGeometry.fromPointXY(QgsPointXY(float(coords[0]), float(coords[1])))
        elif gtype == "MultiPoint":
            pts = [QgsPointXY(float(c[0]), float(c[1])) for c in coords]
            return QgsGeometry.fromMultiPointXY(pts) if pts else None
        elif gtype == "LineString":
            pts = [QgsPointXY(float(c[0]), float(c[1])) for c in coords]
            return QgsGeometry.fromPolylineXY(pts) if len(pts) >= 2 else None
        elif gtype == "MultiLineString":
            lines = [[QgsPointXY(float(c[0]), float(c[1])) for c in line] for line in coords]
            return QgsGeometry.fromMultiPolylineXY(lines) if lines else None
        elif gtype == "Polygon":
            rings = [[QgsPointXY(float(c[0]), float(c[1])) for c in ring] for ring in coords]
            return QgsGeometry.fromPolygonXY(rings) if rings else None
        elif gtype == "MultiPolygon":
            polys = [
                [[QgsPointXY(float(c[0]), float(c[1])) for c in ring] for ring in poly]
                for poly in coords
            ]
            return QgsGeometry.fromMultiPolygonXY(polys) if polys else None
    except Exception:
        pass
    return None


def geojson_to_memory_layer(
    geojson: dict[str, Any],
    layer_name: str,
    iface: Any,
) -> dict[str, Any]:
    """Convert a GeoJSON FeatureCollection dict into a QGIS memory layer.

    Returns a result dict with ``ok``, ``features``, and ``layer_name``.
    """
    features = geojson.get("features", [])
    if not features:
        return {"ok": True, "features": 0, "message": "GeoJSON contained 0 features."}

    # Detect dominant geometry type from features
    geom_types: dict[str, int] = {}
    for f in features:
        gt = (f.get("geometry") or {}).get("type", "")
        if gt:
            base = gt.replace("Multi", "")
            geom_types[base] = geom_types.get(base, 0) + 1

    dominant = max(geom_types, key=geom_types.get) if geom_types else "Point"  # type: ignore[arg-type]
    qgis_geom = {"Point": "Point", "LineString": "LineString", "Polygon": "Polygon"}.get(
        dominant, "Point"
    )

    # Collect all property keys
    prop_keys: list[str] = []
    prop_key_set: set[str] = set()
    for f in features:
        for k in (f.get("properties") or {}):
            if k not in prop_key_set:
                prop_key_set.add(k)
                prop_keys.append(k)

    field_defs = "&".join(f"field={k}:string" for k in prop_keys)
    uri = f"{qgis_geom}?crs=EPSG:4326&{field_defs}" if field_defs else f"{qgis_geom}?crs=EPSG:4326"

    vl = QgsVectorLayer(uri, layer_name, "memory")
    if not vl.isValid():
        return {"ok": False, "error": "Failed to create memory layer."}

    vl.setCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
    dp = vl.dataProvider()

    qgs_feats: list[QgsFeature] = []
    for f in features:
        geom_dict = f.get("geometry")
        if not geom_dict:
            continue
        qg = _geojson_geom_to_qgs(geom_dict)
        if qg is None:
            continue
        feat = QgsFeature(vl.fields())
        feat.setGeometry(qg)
        props = f.get("properties") or {}
        for k in prop_keys:
            idx = vl.fields().indexFromName(k)
            if idx >= 0 and k in props:
                feat.setAttribute(idx, str(props[k])[:500] if props[k] is not None else "")
        qgs_feats.append(feat)

    dp.addFeatures(qgs_feats)
    vl.updateExtents()
    QgsProject.instance().addMapLayer(vl)
    refresh_canvas(iface)

    return {
        "ok": True,
        "features": len(qgs_feats),
        "layer_name": layer_name,
        "message": f"Loaded {len(qgs_feats)} features into layer '{layer_name}'.",
    }


def save_bytes_as_raster_layer(
    data: bytes,
    layer_name: str,
    iface: Any,
    suffix: str = ".tif",
) -> dict[str, Any]:
    """Write raw bytes to a temp file and load as a QGIS raster layer.

    Returns a result dict with ``ok`` and ``layer_name``.
    """
    tmp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    tmp.write(data)
    tmp.close()

    rl = QgsRasterLayer(tmp.name, layer_name)
    if not rl.isValid():
        return {"ok": False, "error": f"Failed to load raster from downloaded data ({suffix})."}

    QgsProject.instance().addMapLayer(rl)
    refresh_canvas(iface)

    return {
        "ok": True,
        "layer_name": layer_name,
        "path": tmp.name,
        "message": f"Loaded raster layer '{layer_name}' ({rl.width()}×{rl.height()} px).",
    }


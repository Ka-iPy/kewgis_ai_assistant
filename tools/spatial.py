"""Planar tools share an explicit metric CRS and geometry-aware index."""

from __future__ import annotations

import math
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeature,
    QgsField,
    QgsGeometry,
    QgsProject,
    QgsSpatialIndex,
    QgsUnitTypes,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QVariant

from ..vector_edits import edit_layer, ensure_field, write_value
from .run_context import is_cancel_requested
from .helpers import refresh_canvas, require_vector_layer


MEASUREMENT_CRS = {
    "type": "string",
    "description": "Optional projected CRS in metres, e.g. EPSG:32631. Defaults to the source metric CRS or a local UTM zone.",
}


def measurement_crs(layer, args):
    source = layer.crs()
    if not source.isValid():
        raise ValueError("Source layer needs a valid CRS")
    if args.get("measurement_crs"):
        crs = QgsCoordinateReferenceSystem(args["measurement_crs"])
        if not crs.isValid() or crs.isGeographic() or crs.mapUnits() != QgsUnitTypes.DistanceMeters:
            raise ValueError("measurement_crs must be a projected CRS in metres")
        return crs
    if not source.isGeographic() and source.mapUnits() == QgsUnitTypes.DistanceMeters:
        return source
    transform = QgsCoordinateTransform(
        source, QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance()
    )
    extent = transform.transformBoundingBox(layer.extent())
    center = extent.center()
    if extent.width() > 6 or extent.height() > 8 or not -80 <= center.y() <= 84:
        raise ValueError("Supply a suitable projected measurement_crs for this extent")
    zone = min(60, max(1, int((center.x() + 180) // 6) + 1))
    code = (32600 if center.y() >= 0 else 32700) + zone
    return QgsCoordinateReferenceSystem(f"EPSG:{code}")


def transformer(layer, crs):
    if not layer.crs().isValid():
        raise ValueError(f"Missing CRS on {layer.name()}")
    tx = QgsCoordinateTransform(layer.crs(), crs, QgsProject.instance())

    def project(feature):
        geom = QgsGeometry(feature.geometry())
        if geom.isEmpty():
            raise ValueError(f"Empty geometry on {layer.name()} feature {feature.id()}")
        if not tx.isShortCircuited():
            geom.transform(tx)
        return geom

    return project


def index_layer(layer, crs, values=None):
    index = QgsSpatialIndex(flags=QgsSpatialIndex.FlagStoreFeatureGeometries)
    project = transformer(layer, crs)
    count = 0
    for feature in layer.getFeatures():
        if is_cancel_requested():
            raise ValueError("Cancelled")
        if values is not None and feature.id() not in values:
            continue
        if not feature.hasGeometry() or feature.geometry().isEmpty():
            continue
        item = QgsFeature(feature.id())
        item.setGeometry(project(feature))
        if not index.addFeature(item):
            raise ValueError(f"Cannot index feature {feature.id()}")
        count += 1
    if count == 0:
        raise ValueError(f"No usable target features in {layer.name()!r}")
    return index


def nearest(index, geom):
    ids = index.nearestNeighbor(geom, 1)
    if not ids:
        raise ValueError("No nearest feature found")
    distance = geom.distance(index.geometry(ids[0]))
    if distance < 0 or not math.isfinite(distance):
        raise ValueError("Could not measure distance")
    return distance


def write_metric(iface, layer, crs, field, evaluate, unit):
    project = transformer(layer, crs)
    count = 0
    with edit_layer(layer, f"Gaia: calculate {field}", is_cancel_requested):
        column = ensure_field(layer, QgsField(field, QVariant.Double))
        for feature in layer.getFeatures():
            if is_cancel_requested():
                raise ValueError("Cancelled")
            value = evaluate(project(feature))
            if not math.isfinite(value):
                raise ValueError(f"Invalid value for feature {feature.id()}")
            write_value(layer, feature.id(), column, value)
            count += 1
    layer.triggerRepaint()
    refresh_canvas(iface)
    return {
        "ok": True,
        "layer_name": layer.name(),
        "layer_id": layer.id(),
        "output_field": field,
        "features_updated": count,
        "measurement_crs": crs.authid(),
        "units": unit,
    }


def distance_field(iface, args, source_name, target_name, field):
    layer = require_vector_layer(source_name)
    target = require_vector_layer(target_name)
    crs = measurement_crs(layer, args)
    index = index_layer(target, crs)
    return write_metric(iface, layer, crs, field, lambda geom: nearest(index, geom), "m")


def density(iface, args, *, lines):
    """Compute each zone directly against the index. No synthetic feature ID join."""
    layer = require_vector_layer(args["layer_name"])
    target = require_vector_layer(args["line_layer" if lines else "point_layer"])
    if layer.geometryType() != QgsWkbTypes.PolygonGeometry:
        raise ValueError("Density requires polygon zones")
    if target.geometryType() != (QgsWkbTypes.LineGeometry if lines else QgsWkbTypes.PointGeometry):
        raise ValueError("Incorrect density target geometry type")
    radius = float(args.get("search_radius", 0))
    if not math.isfinite(radius) or radius < 0:
        raise ValueError("search_radius must be nonnegative in metres")
    field = args.get("output_field", "ln_den" if lines else "pt_den")
    crs = measurement_crs(layer, args)
    index = index_layer(target, crs)

    def evaluate(geom):
        zone = geom.buffer(radius, 8) if radius else geom
        area = zone.area()
        if area <= 0 or not zone.isGeosValid():
            raise ValueError("Invalid or empty density zone")
        total = 0
        for fid in index.intersects(zone.boundingBox()):
            item = index.geometry(fid)
            if not zone.intersects(item):
                continue
            if lines:
                clipped = zone.intersection(item)
                if clipped.isNull():
                    raise ValueError("Line intersection failed")
                total += clipped.length()
            else:
                total += 1
        return total / area

    return write_metric(iface, layer, crs, field, evaluate, "m/m²" if lines else "features/m²")


PREDICATES = {
    "intersects": 0,
    "contains": 1,
    "disjoint": 2,
    "equals": 3,
    "touches": 4,
    "overlaps": 5,
    "within": 6,
    "crosses": 7,
}


def predicate_code(value):
    if isinstance(value, str):
        value = PREDICATES.get(value.lower())
    if type(value) is not int or value not in PREDICATES.values():
        raise ValueError("Unknown spatial predicate")
    return value

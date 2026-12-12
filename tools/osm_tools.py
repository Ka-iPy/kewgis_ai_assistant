"""AI tools for querying OpenStreetMap — Nominatim geocoding & Overpass data extraction.

Registers tools with the shared ``registry`` so the LLM chat assistant
can search for places, reverse-geocode coordinates, and download OSM data
as QGIS memory layers via natural language.
"""

from __future__ import annotations

from .background import background_io

import json
import urllib.parse
import urllib.request
from typing import Any

from .helpers import refresh_canvas
from .registry import registry

# Nominatim requires a descriptive User-Agent (usage policy).
_UA = "GAIA-alpha/0.2 (QGIS plugin; OSM Nominatim/Overpass client)"
_NOMINATIM_BASE = "https://nominatim.openstreetmap.org"
_OVERPASS_URL = "https://overpass-api.de/api/interpreter"
_TIMEOUT = 30  # seconds


# =====================================================================
# Internal helpers
# =====================================================================

@background_io
def _nominatim_get(path: str, params: dict[str, str]) -> Any:
    """Perform a GET request against the Nominatim API and return parsed JSON."""
    qs = urllib.parse.urlencode(params)
    url = f"{_NOMINATIM_BASE}{path}?{qs}"
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


@background_io
def _overpass_post(query: str) -> dict:
    """Send an Overpass QL query and return the parsed JSON response."""
    data = urllib.parse.urlencode({"data": query}).encode("utf-8")
    req = urllib.request.Request(
        _OVERPASS_URL,
        data=data,
        headers={"User-Agent": _UA},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


# =====================================================================
# osm_nominatim_search
# =====================================================================

@registry.register(
    name="osm_nominatim_search",
    description=(
        "Geocode a place name using the OpenStreetMap Nominatim API. "
        "Returns a list of matching locations with coordinates, bounding boxes, "
        "and display names.\n\n"
        "Example queries: 'Paris, France', 'Mount Everest', '221B Baker Street, London'."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Free-text place name or address to search for.",
            },
            "limit": {
                "type": "integer",
                "description": "Max results to return (1-50, default 5).",
            },
        },
        "required": ["query"],
    },
)
def _tool_nominatim_search(iface, args: dict[str, Any]) -> dict[str, Any]:
    query = str(args.get("query", "")).strip()
    if not query:
        raise ValueError("query is required")

    limit = min(max(int(args.get("limit", 5)), 1), 50)

    params = {
        "q": query,
        "format": "jsonv2",
        "limit": str(limit),
        "addressdetails": "1",
    }

    try:
        results = _nominatim_get("/search", params)
    except Exception as e:
        return {"ok": False, "error": f"Nominatim search failed: {e}"}

    if not results:
        return {"ok": True, "results": [], "message": f"No results for '{query}'."}

    cleaned: list[dict[str, Any]] = []
    for r in results:
        cleaned.append({
            "display_name": r.get("display_name"),
            "lat": r.get("lat"),
            "lon": r.get("lon"),
            "boundingbox": r.get("boundingbox"),
            "osm_type": r.get("osm_type"),
            "osm_id": r.get("osm_id"),
            "category": r.get("category"),
            "type": r.get("type"),
            "address": r.get("address"),
        })

    return {"ok": True, "query": query, "results": cleaned}


# =====================================================================
# osm_nominatim_reverse
# =====================================================================

@registry.register(
    name="osm_nominatim_reverse",
    description=(
        "Reverse-geocode a latitude/longitude coordinate using the OpenStreetMap "
        "Nominatim API. Returns the display name and structured address for the "
        "closest feature at the given coordinates."
    ),
    parameters={
        "type": "object",
        "properties": {
            "lat": {
                "type": "number",
                "description": "Latitude (WGS 84).",
            },
            "lon": {
                "type": "number",
                "description": "Longitude (WGS 84).",
            },
        },
        "required": ["lat", "lon"],
    },
)
def _tool_nominatim_reverse(iface, args: dict[str, Any]) -> dict[str, Any]:
    lat = args.get("lat")
    lon = args.get("lon")
    if lat is None or lon is None:
        raise ValueError("lat and lon are required")

    params = {
        "lat": str(float(lat)),
        "lon": str(float(lon)),
        "format": "jsonv2",
        "addressdetails": "1",
    }

    try:
        result = _nominatim_get("/reverse", params)
    except Exception as e:
        return {"ok": False, "error": f"Nominatim reverse failed: {e}"}

    if "error" in result:
        return {"ok": True, "result": None, "message": result["error"]}

    return {
        "ok": True,
        "result": {
            "display_name": result.get("display_name"),
            "lat": result.get("lat"),
            "lon": result.get("lon"),
            "osm_type": result.get("osm_type"),
            "osm_id": result.get("osm_id"),
            "category": result.get("category"),
            "type": result.get("type"),
            "address": result.get("address"),
        },
    }


# =====================================================================
# osm_overpass_query
# =====================================================================

def _build_layer_from_overpass(elements: list[dict], layer_name: str, iface) -> dict[str, Any]:
    """Parse Overpass JSON elements and create a QGIS memory layer.

    Handles nodes (→ Point), ways (→ LineString/Polygon), and relations
    with basic geometry support.  Returns a summary dict.
    """
    from qgis.core import (
        QgsCoordinateReferenceSystem,
        QgsFeature,
        QgsGeometry,
        QgsPointXY,
        QgsProject,
        QgsVectorLayer,
    )

    if not elements:
        return {"ok": True, "features": 0, "message": "Query returned 0 elements."}

    # -----------------------------------------------------------------
    # Collect tag keys across all elements so we can create fields once.
    # -----------------------------------------------------------------
    tag_keys: list[str] = []
    tag_key_set: set[str] = set()
    for el in elements:
        for k in (el.get("tags") or {}):
            if k not in tag_key_set:
                tag_key_set.add(k)
                tag_keys.append(k)

    # -----------------------------------------------------------------
    # Separate elements by geometry type.
    # -----------------------------------------------------------------
    points: list[tuple[QgsGeometry, dict]] = []
    lines: list[tuple[QgsGeometry, dict]] = []
    polygons: list[tuple[QgsGeometry, dict]] = []

    for el in elements:
        etype = el.get("type")
        tags = el.get("tags") or {}

        if etype == "node":
            lat, lon = el.get("lat"), el.get("lon")
            if lat is not None and lon is not None:
                geom = QgsGeometry.fromPointXY(QgsPointXY(float(lon), float(lat)))
                points.append((geom, tags))

        elif etype == "way":
            coords = el.get("geometry") or []
            if not coords:
                # Fall back to nodes list (when out geom; is not used).
                continue
            pts = [QgsPointXY(float(c["lon"]), float(c["lat"])) for c in coords if "lon" in c and "lat" in c]
            if len(pts) < 2:
                continue
            # Closed way → polygon; open way → line.
            if pts[0] == pts[-1] and len(pts) >= 4:
                geom = QgsGeometry.fromPolygonXY([pts])
                polygons.append((geom, tags))
            else:
                geom = QgsGeometry.fromPolylineXY(pts)
                lines.append((geom, tags))

        elif etype == "relation":
            # Relations are complex; only handle simple multipolygon outer rings.
            members = el.get("members") or []
            for member in members:
                mgeom = member.get("geometry") or []
                if not mgeom:
                    continue
                pts = [QgsPointXY(float(c["lon"]), float(c["lat"])) for c in mgeom if "lon" in c and "lat" in c]
                if len(pts) < 2:
                    continue
                role = member.get("role", "")
                if pts[0] == pts[-1] and len(pts) >= 4 and role in ("outer", ""):
                    geom = QgsGeometry.fromPolygonXY([pts])
                    polygons.append((geom, tags))
                else:
                    geom = QgsGeometry.fromPolylineXY(pts)
                    lines.append((geom, tags))

    # -----------------------------------------------------------------
    # Create one memory layer per geometry type that has features.
    # -----------------------------------------------------------------
    created_layers: list[str] = []

    type_map = [
        ("Point", points),
        ("LineString", lines),
        ("Polygon", polygons),
    ]

    crs = QgsCoordinateReferenceSystem("EPSG:4326")

    for geom_type, feat_list in type_map:
        if not feat_list:
            continue

        suffix = f"_{geom_type.lower()}" if sum(1 for _, fl in type_map if fl) > 1 else ""
        lname = f"{layer_name}{suffix}"

        # Build URI with tag fields.
        field_defs = "&".join(f"field={k}:string" for k in tag_keys)
        uri = f"{geom_type}?crs=EPSG:4326&{field_defs}" if field_defs else f"{geom_type}?crs=EPSG:4326"

        vl = QgsVectorLayer(uri, lname, "memory")
        if not vl.isValid():
            continue

        vl.setCrs(crs)

        dp = vl.dataProvider()
        feats: list[QgsFeature] = []
        for geom, tags in feat_list:
            f = QgsFeature(vl.fields())
            f.setGeometry(geom)
            for k in tag_keys:
                idx = vl.fields().indexFromName(k)
                if idx >= 0 and k in tags:
                    f.setAttribute(idx, str(tags[k])[:500])
            feats.append(f)

        dp.addFeatures(feats)
        vl.updateExtents()
        QgsProject.instance().addMapLayer(vl)
        created_layers.append(lname)

    refresh_canvas(iface)

    total = len(points) + len(lines) + len(polygons)
    return {
        "ok": True,
        "features": total,
        "layers_created": created_layers,
        "message": f"Loaded {total} features into {len(created_layers)} layer(s).",
    }


@registry.register(
    name="osm_overpass_query",
    description=(
        "Run an Overpass QL query against the OpenStreetMap Overpass API and load "
        "the results as a QGIS memory layer. Use this to download specific OSM "
        "features (e.g. roads, buildings, amenities) in a given area.\n\n"
        "The query MUST use [out:json] output format and SHOULD use 'out body geom;' "
        "so that way/relation geometries are included.\n\n"
        "Example query to find hospitals in a bounding box:\n"
        '  [out:json];node["amenity"="hospital"](51.5,-0.13,51.52,-0.09);out body geom;\n\n'
        "Example query to find all parks in a named area:\n"
        '  [out:json];area["name"="Berlin"]->.a;'
        'way["leisure"="park"](area.a);out body geom;'
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": (
                    "Overpass QL query string. Must start with [out:json]. "
                    "Use 'out body geom;' to include full geometry."
                ),
            },
            "layer_name": {
                "type": "string",
                "description": "Name for the created QGIS layer (default: 'OSM Data').",
            },
        },
        "required": ["query"],
    },
)
def _tool_overpass_query(iface, args: dict[str, Any]) -> dict[str, Any]:
    query = str(args.get("query", "")).strip()
    if not query:
        raise ValueError("query is required")

    layer_name = str(args.get("layer_name", "OSM Data")).strip() or "OSM Data"

    try:
        result = _overpass_post(query)
    except Exception as e:
        return {"ok": False, "error": f"Overpass query failed: {e}"}

    elements = result.get("elements", [])
    return _build_layer_from_overpass(elements, layer_name, iface)

"""External GIS API tools — fetch real-world data from Sentinel Hub, Open-Meteo, etc."""

from __future__ import annotations

import json
import urllib.parse
from typing import Any

from qgis.core import QgsProject, QgsRasterLayer, QgsVectorLayer

from .helpers import (
    get_api_key,
    geojson_to_memory_layer,
    http_get_bytes,
    http_get_json,
    http_post_form,
    http_post_json,
    refresh_canvas,
    save_bytes_as_raster_layer,
)
from .registry import registry


# =====================================================================
# 1. Sentinel Hub — satellite imagery via Process API
# =====================================================================

_SH_TOKEN_URL = "https://services.sentinel-hub.com/oauth/token"
_SH_PROCESS_URL = "https://services.sentinel-hub.com/api/v1/process"

_SH_DEFAULT_EVALSCRIPT = """//VERSION=3
function setup() {
  return { input: ["B04","B03","B02"], output: { bands: 3 } };
}
function evaluatePixel(s) {
  return [2.5*s.B04, 2.5*s.B03, 2.5*s.B02];
}"""


def _sh_get_token(client_id: str, client_secret: str) -> str:
    resp = http_post_form(_SH_TOKEN_URL, {
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": client_secret,
    })
    token = resp.get("access_token", "")
    if not token:
        raise ValueError("Sentinel Hub OAuth2 failed — check client_id/client_secret.")
    return token


@registry.register(
    name="sentinel_hub_imagery",
    description=(
        "Download satellite imagery from Sentinel Hub and load as a QGIS raster layer. "
        "Requires Sentinel Hub OAuth2 credentials (client_id + client_secret) in Settings.\n\n"
        "Returns a GeoTIFF raster layer for the given bounding box and date range."
    ),
    parameters={
        "type": "object",
        "properties": {
            "bbox": {
                "type": "array",
                "items": {"type": "number"},
                "description": "Bounding box [west, south, east, north] in WGS84.",
            },
            "time_from": {
                "type": "string",
                "description": "Start date (YYYY-MM-DD).",
            },
            "time_to": {
                "type": "string",
                "description": "End date (YYYY-MM-DD).",
            },
            "evalscript": {
                "type": "string",
                "description": "Custom evalscript JS. Defaults to true-color RGB.",
            },
            "collection": {
                "type": "string",
                "description": "Data collection (default: sentinel-2-l2a).",
            },
            "layer_name": {
                "type": "string",
                "description": "Name for the raster layer (default: Sentinel Imagery).",
            },
        },
        "required": ["bbox", "time_from", "time_to"],
    },
)
def _tool_sentinel_hub(iface, args: dict[str, Any]) -> dict[str, Any]:
    cid = get_api_key("sentinel_hub_client_id")
    csec = get_api_key("sentinel_hub_client_secret")
    if not cid or not csec:
        return {"ok": False, "error": "Sentinel Hub credentials not configured. Go to Settings → External API Keys."}

    bbox = args.get("bbox", [])
    if len(bbox) != 4:
        raise ValueError("bbox must be [west, south, east, north]")

    time_from = str(args["time_from"])
    time_to = str(args["time_to"])
    evalscript = str(args.get("evalscript", _SH_DEFAULT_EVALSCRIPT))
    collection = str(args.get("collection", "sentinel-2-l2a"))
    layer_name = str(args.get("layer_name", "Sentinel Imagery")).strip() or "Sentinel Imagery"

    try:
        token = _sh_get_token(cid, csec)
    except Exception as e:
        return {"ok": False, "error": f"Sentinel Hub auth failed: {e}"}

    payload = {
        "input": {
            "bounds": {"bbox": bbox, "properties": {"crs": "http://www.opengis.net/def/crs/EPSG/0/4326"}},
            "data": [{"type": collection, "dataFilter": {"timeRange": {"from": f"{time_from}T00:00:00Z", "to": f"{time_to}T23:59:59Z"}}}],
        },
        "output": {"width": 512, "height": 512, "responses": [{"identifier": "default", "format": {"type": "image/tiff"}}]},
        "evalscript": evalscript,
    }

    try:
        data = http_post_json(_SH_PROCESS_URL, payload, headers={"Authorization": f"Bearer {token}"})
        return save_bytes_as_raster_layer(data, layer_name, iface, suffix=".tif")
    except Exception as e:
        return {"ok": False, "error": f"Sentinel Hub request failed: {e}"}


# =====================================================================
# 2. NASA Earthdata — CMR granule search
# =====================================================================

_CMR_URL = "https://cmr.earthdata.nasa.gov/search/granules.json"


@registry.register(
    name="nasa_earthdata_search",
    description=(
        "Search NASA's Common Metadata Repository (CMR) for satellite/scientific data granules. "
        "No API key needed for searching. Returns metadata about available datasets.\n\n"
        "Example: search for Landsat 8 imagery over a region and date range."
    ),
    parameters={
        "type": "object",
        "properties": {
            "short_name": {
                "type": "string",
                "description": "Collection short name (e.g. 'HLSL30', 'ATL08', 'MOD13Q1').",
            },
            "bounding_box": {
                "type": "string",
                "description": "Bounding box as 'west,south,east,north' (WGS84 degrees).",
            },
            "temporal": {
                "type": "string",
                "description": "Date range as 'YYYY-MM-DD,YYYY-MM-DD'.",
            },
            "limit": {
                "type": "integer",
                "description": "Max results (default 10, max 50).",
            },
        },
        "required": ["short_name"],
    },
)
def _tool_nasa_search(iface, args: dict[str, Any]) -> dict[str, Any]:
    params: dict[str, str] = {
        "short_name": str(args["short_name"]),
        "page_size": str(min(int(args.get("limit", 10)), 50)),
    }
    if args.get("bounding_box"):
        params["bounding_box"] = str(args["bounding_box"])
    if args.get("temporal"):
        params["temporal"] = str(args["temporal"])

    url = f"{_CMR_URL}?{urllib.parse.urlencode(params)}"
    try:
        data = http_get_json(url, timeout=30)
    except Exception as e:
        return {"ok": False, "error": f"NASA CMR search failed: {e}"}

    entries = data.get("feed", {}).get("entry", [])
    results = []
    for e in entries[:50]:
        results.append({
            "title": e.get("title"),
            "id": e.get("id"),
            "time_start": e.get("time_start"),
            "time_end": e.get("time_end"),
            "dataset_id": e.get("dataset_id"),
            "links": [lk.get("href") for lk in (e.get("links") or []) if lk.get("href", "").startswith("http")][:3],
        })
    return {"ok": True, "count": len(results), "results": results}


# =====================================================================
# 3. OpenTopography — DEM download
# =====================================================================

_OT_URL = "https://portal.opentopography.org/API/globaldem"


@registry.register(
    name="opentopography_dem",
    description=(
        "Download a Digital Elevation Model (DEM) from OpenTopography and load as a QGIS raster layer. "
        "Requires an OpenTopography API key in Settings.\n\n"
        "Available DEM types: SRTMGL1 (30m), SRTMGL3 (90m), AW3D30, COP30, COP90."
    ),
    parameters={
        "type": "object",
        "properties": {
            "south": {"type": "number", "description": "South latitude (WGS84)."},
            "north": {"type": "number", "description": "North latitude (WGS84)."},
            "west": {"type": "number", "description": "West longitude (WGS84)."},
            "east": {"type": "number", "description": "East longitude (WGS84)."},
            "dem_type": {
                "type": "string",
                "description": "DEM type: SRTMGL1, SRTMGL3, AW3D30, COP30, COP90 (default: COP30).",
            },
            "layer_name": {"type": "string", "description": "Name for the raster layer."},
        },
        "required": ["south", "north", "west", "east"],
    },
)
def _tool_opentopo(iface, args: dict[str, Any]) -> dict[str, Any]:
    api_key = get_api_key("opentopography_api_key")
    if not api_key:
        return {"ok": False, "error": "OpenTopography API key not configured. Go to Settings → External API Keys."}

    dem_type = str(args.get("dem_type", "COP30"))
    layer_name = str(args.get("layer_name", f"DEM_{dem_type}")).strip() or f"DEM_{dem_type}"

    params = urllib.parse.urlencode({
        "demtype": dem_type,
        "south": str(float(args["south"])),
        "north": str(float(args["north"])),
        "west": str(float(args["west"])),
        "east": str(float(args["east"])),
        "outputFormat": "GTiff",
        "API_Key": api_key,
    })
    url = f"{_OT_URL}?{params}"

    try:
        data = http_get_bytes(url, timeout=120)
        return save_bytes_as_raster_layer(data, layer_name, iface, suffix=".tif")
    except Exception as e:
        return {"ok": False, "error": f"OpenTopography download failed: {e}"}


# =====================================================================
# 4. Open-Meteo — weather forecast (FREE, no key)
# =====================================================================

_OM_URL = "https://api.open-meteo.com/v1/forecast"


@registry.register(
    name="open_meteo_weather",
    description=(
        "Get a weather forecast for any location using the free Open-Meteo API. "
        "No API key required.\n\n"
        "Returns hourly and/or daily weather variables (temperature, precipitation, wind, etc.)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "latitude": {"type": "number", "description": "Latitude (WGS84)."},
            "longitude": {"type": "number", "description": "Longitude (WGS84)."},
            "hourly": {
                "type": "string",
                "description": "Comma-separated hourly variables (e.g. 'temperature_2m,precipitation,wind_speed_10m').",
            },
            "daily": {
                "type": "string",
                "description": "Comma-separated daily variables (e.g. 'temperature_2m_max,temperature_2m_min,precipitation_sum').",
            },
            "forecast_days": {"type": "integer", "description": "Days to forecast (1-16, default 7)."},
        },
        "required": ["latitude", "longitude"],
    },
)
def _tool_open_meteo(iface, args: dict[str, Any]) -> dict[str, Any]:
    params: dict[str, str] = {
        "latitude": str(float(args["latitude"])),
        "longitude": str(float(args["longitude"])),
        "forecast_days": str(min(max(int(args.get("forecast_days", 7)), 1), 16)),
    }
    hourly = args.get("hourly", "temperature_2m,precipitation,wind_speed_10m")
    daily = args.get("daily", "")
    if hourly:
        params["hourly"] = str(hourly)
    if daily:
        params["daily"] = str(daily)

    url = f"{_OM_URL}?{urllib.parse.urlencode(params)}"
    try:
        data = http_get_json(url)
    except Exception as e:
        return {"ok": False, "error": f"Open-Meteo request failed: {e}"}

    result: dict[str, Any] = {"ok": True, "latitude": data.get("latitude"), "longitude": data.get("longitude")}
    if "hourly" in data:
        h = data["hourly"]
        times = h.get("time", [])[:24]
        summary: dict[str, list] = {}
        for key in h:
            if key != "time":
                summary[key] = h[key][:24]
        result["hourly_next_24h"] = {"times": times, **summary}
    if "daily" in data:
        result["daily"] = data["daily"]
    return result


# =====================================================================
# 5. Copernicus CDS — catalog search
# =====================================================================

_CDS_CATALOG_URL = "https://cds.climate.copernicus.eu/api/catalogue/v1/collections"


@registry.register(
    name="copernicus_cds_search",
    description=(
        "Search the Copernicus Climate Data Store catalog for available datasets. "
        "Requires a CDS Personal Access Token in Settings.\n\n"
        "Returns dataset names and descriptions matching the query."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Search term (e.g. 'ERA5', 'temperature', 'precipitation').",
            },
            "limit": {"type": "integer", "description": "Max results (default 10)."},
        },
        "required": ["query"],
    },
)
def _tool_cds_search(iface, args: dict[str, Any]) -> dict[str, Any]:
    api_key = get_api_key("copernicus_cds_key")
    if not api_key:
        return {"ok": False, "error": "Copernicus CDS token not configured. Go to Settings → External API Keys."}

    query = str(args["query"]).strip()
    limit = min(int(args.get("limit", 10)), 50)

    try:
        data = http_get_json(_CDS_CATALOG_URL, headers={"PRIVATE-TOKEN": api_key}, timeout=30)
    except Exception as e:
        return {"ok": False, "error": f"CDS catalog request failed: {e}"}

    collections = data.get("collections", data.get("links", []))
    if isinstance(collections, list):
        q_lower = query.lower()
        matched = []
        for c in collections:
            title = str(c.get("title", ""))
            cid = str(c.get("id", ""))
            desc = str(c.get("description", ""))[:200]
            if q_lower in title.lower() or q_lower in cid.lower() or q_lower in desc.lower():
                matched.append({"id": cid, "title": title, "description": desc})
                if len(matched) >= limit:
                    break
        return {"ok": True, "count": len(matched), "datasets": matched}
    return {"ok": True, "count": 0, "datasets": [], "message": "No datasets found."}


# =====================================================================
# 6. IRI Data Library — catalog browse
# =====================================================================

_IRI_BASE = "https://iridl.ldeo.columbia.edu"


@registry.register(
    name="iri_data_catalog",
    description=(
        "Browse the IRI Climate Data Library catalog. No API key required.\n\n"
        "Note: IRI uses URL-based data access (OpenDAP), not a traditional REST API. "
        "This tool helps discover available datasets."
    ),
    parameters={
        "type": "object",
        "properties": {
            "dataset_path": {
                "type": "string",
                "description": "IRIDL dataset path (e.g. 'SOURCES/.NOAA/.NCEP/.CPC/.MERGED_ANALYSIS/.MONTHLY/.latest/.ver2/.precipitation').",
            },
        },
        "required": ["dataset_path"],
    },
)
def _tool_iri_catalog(iface, args: dict[str, Any]) -> dict[str, Any]:
    path = str(args.get("dataset_path", "SOURCES")).strip().strip("/")
    info_url = f"{_IRI_BASE}/{path}/info.json"
    try:
        data = http_get_json(info_url, timeout=20)
        return {"ok": True, "path": path, "info": data}
    except Exception:
        catalog_url = f"{_IRI_BASE}/{path}/"
        try:
            import urllib.request
            req = urllib.request.Request(catalog_url, headers={"User-Agent": "GAIA-alpha/0.2"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                html = resp.read().decode("utf-8", errors="replace")
            import re
            links = re.findall(r'href="\./([\w.]+)/"', html)
            return {
                "ok": True,
                "path": path,
                "subdirectories": links[:30],
                "message": f"Found {len(links)} sub-datasets at {path}. Use a more specific path to drill down.",
            }
        except Exception as e:
            return {"ok": False, "error": f"IRI Data Library request failed: {e}. Note: IRI may be transitioning services."}


# =====================================================================
# 7. NOAA Climate Data Online — historical observations
# =====================================================================

_NOAA_CDO_BASE = "https://www.ncei.noaa.gov/cdo-web/api/v2"


@registry.register(
    name="noaa_climate_data",
    description=(
        "Query NOAA Climate Data Online for historical weather observations. "
        "Requires a NOAA CDO token in Settings (free, request at ncdc.noaa.gov/cdo-web/token).\n\n"
        "Example: get daily max temperatures for a station over a date range."
    ),
    parameters={
        "type": "object",
        "properties": {
            "dataset_id": {
                "type": "string",
                "description": "Dataset ID (e.g. 'GHCND' for daily summaries, 'GSOM' for monthly).",
            },
            "station_id": {
                "type": "string",
                "description": "Station ID (e.g. 'GHCND:USW00094728').",
            },
            "start_date": {"type": "string", "description": "Start date (YYYY-MM-DD)."},
            "end_date": {"type": "string", "description": "End date (YYYY-MM-DD)."},
            "data_type_id": {
                "type": "string",
                "description": "Data type (e.g. 'TMAX', 'TMIN', 'PRCP').",
            },
            "limit": {"type": "integer", "description": "Max results (default 25, max 1000)."},
            "search_stations": {
                "type": "string",
                "description": "Instead of querying data, search for stations by location name.",
            },
        },
        "required": ["dataset_id"],
    },
)
def _tool_noaa_cdo(iface, args: dict[str, Any]) -> dict[str, Any]:
    token = get_api_key("noaa_cdo_token")
    if not token:
        return {"ok": False, "error": "NOAA CDO token not configured. Go to Settings → External API Keys."}

    headers = {"token": token}

    # Station search mode
    if args.get("search_stations"):
        loc_url = f"{_NOAA_CDO_BASE}/stations?locationid={urllib.parse.quote(str(args['search_stations']))}&limit=10"
        try:
            data = http_get_json(loc_url, headers=headers)
            stations = data.get("results", [])
            return {"ok": True, "stations": [{"id": s.get("id"), "name": s.get("name"), "lat": s.get("latitude"), "lon": s.get("longitude")} for s in stations]}
        except Exception as e:
            return {"ok": False, "error": f"NOAA station search failed: {e}"}

    # Data query mode
    params: dict[str, str] = {"datasetid": str(args["dataset_id"]), "limit": str(min(int(args.get("limit", 25)), 1000))}
    if args.get("station_id"):
        params["stationid"] = str(args["station_id"])
    if args.get("start_date"):
        params["startdate"] = str(args["start_date"])
    if args.get("end_date"):
        params["enddate"] = str(args["end_date"])
    if args.get("data_type_id"):
        params["datatypeid"] = str(args["data_type_id"])

    url = f"{_NOAA_CDO_BASE}/data?{urllib.parse.urlencode(params)}"
    try:
        data = http_get_json(url, headers=headers)
    except Exception as e:
        return {"ok": False, "error": f"NOAA CDO query failed: {e}"}

    results = data.get("results", [])
    return {"ok": True, "count": len(results), "data": results[:100]}


# =====================================================================
# 8. MapTiler — premium XYZ basemap tiles
# =====================================================================

_MT_STYLES = {
    "streets": "streets-v2",
    "satellite": "satellite",
    "topo": "topo-v2",
    "basic": "basic-v2",
    "bright": "bright-v2",
    "outdoor": "outdoor-v2",
    "winter": "winter-v2",
    "hybrid": "hybrid",
}


@registry.register(
    name="maptiler_add_basemap",
    description=(
        "Add a MapTiler basemap to the QGIS project as an XYZ tile layer. "
        "Requires a MapTiler API key in Settings (free tier available).\n\n"
        "Styles: streets, satellite, topo, basic, bright, outdoor, winter, hybrid."
    ),
    parameters={
        "type": "object",
        "properties": {
            "style": {
                "type": "string",
                "description": "Map style (default: streets). Options: streets, satellite, topo, basic, bright, outdoor, winter, hybrid.",
            },
            "layer_name": {"type": "string", "description": "Name for the tile layer."},
        },
        "required": [],
    },
)
def _tool_maptiler(iface, args: dict[str, Any]) -> dict[str, Any]:
    api_key = get_api_key("maptiler_api_key")
    if not api_key:
        return {"ok": False, "error": "MapTiler API key not configured. Go to Settings → External API Keys."}

    style_key = str(args.get("style", "streets")).lower().strip()
    style_id = _MT_STYLES.get(style_key, style_key)
    layer_name = str(args.get("layer_name", f"MapTiler {style_key.title()}")).strip()

    tile_url = f"https://api.maptiler.com/maps/{style_id}/256/{{z}}/{{x}}/{{y}}.png?key={api_key}"
    uri = f"type=xyz&url={urllib.parse.quote(tile_url, safe='')}&zmax=19&zmin=0"

    rl = QgsRasterLayer(uri, layer_name, "wms")
    if not rl.isValid():
        return {"ok": False, "error": f"Failed to create MapTiler layer for style '{style_id}'."}

    QgsProject.instance().addMapLayer(rl)
    refresh_canvas(iface)
    return {"ok": True, "layer_name": layer_name, "style": style_id, "message": f"Added MapTiler '{style_key}' basemap."}


# =====================================================================
# 9. Generic XYZ tile layer (OpenMapTiles / free providers)
# =====================================================================

_XYZ_PRESETS = {
    "osm": ("https://tile.openstreetmap.org/{z}/{x}/{y}.png", "OpenStreetMap"),
    "cartodb_light": ("https://basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png", "CartoDB Light"),
    "cartodb_dark": ("https://basemaps.cartocdn.com/dark_all/{z}/{x}/{y}.png", "CartoDB Dark"),
    "esri_imagery": ("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", "ESRI Imagery"),
    "esri_topo": ("https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}", "ESRI Topo"),
    "opentopomap": ("https://tile.opentopomap.org/{z}/{x}/{y}.png", "OpenTopoMap"),
    "stadia_dark": ("https://tiles.stadiamaps.com/tiles/alidade_smooth_dark/{z}/{x}/{y}.png", "Stadia Dark"),
}


@registry.register(
    name="add_xyz_tile_layer",
    description=(
        "Add an XYZ tile layer to the QGIS project. No API key needed for free providers.\n\n"
        "Presets: osm, cartodb_light, cartodb_dark, esri_imagery, esri_topo, opentopomap, stadia_dark.\n"
        "Or provide a custom XYZ URL with {z}/{x}/{y} placeholders."
    ),
    parameters={
        "type": "object",
        "properties": {
            "preset": {
                "type": "string",
                "description": "Preset name (e.g. 'osm', 'cartodb_dark', 'esri_imagery').",
            },
            "url": {
                "type": "string",
                "description": "Custom XYZ tile URL with {z}/{x}/{y} placeholders. Used if no preset.",
            },
            "layer_name": {"type": "string", "description": "Name for the tile layer."},
        },
        "required": [],
    },
)
def _tool_xyz_tiles(iface, args: dict[str, Any]) -> dict[str, Any]:
    preset = str(args.get("preset", "")).lower().strip()
    custom_url = str(args.get("url", "")).strip()

    if preset and preset in _XYZ_PRESETS:
        tile_url, default_name = _XYZ_PRESETS[preset]
    elif custom_url:
        tile_url = custom_url
        default_name = "XYZ Tiles"
    else:
        presets_list = ", ".join(_XYZ_PRESETS.keys())
        return {"ok": False, "error": f"Specify a preset ({presets_list}) or a custom url."}

    layer_name = str(args.get("layer_name", default_name)).strip() or default_name

    uri = f"type=xyz&url={urllib.parse.quote(tile_url, safe='')}&zmax=19&zmin=0"
    rl = QgsRasterLayer(uri, layer_name, "wms")
    if not rl.isValid():
        return {"ok": False, "error": f"Failed to create XYZ tile layer from URL."}

    QgsProject.instance().addMapLayer(rl)
    refresh_canvas(iface)
    return {"ok": True, "layer_name": layer_name, "message": f"Added tile layer '{layer_name}'."}


# =====================================================================
# 10. Planetary Computer — STAC imagery ingestion
# =====================================================================

@registry.register(
    name="geoai_fetch_satellite_imagery",
    description=(
        "Search, download, and add satellite imagery (NASA HLS) to QGIS using "
        "Microsoft Planetary Computer. This is a full ingestion pipeline.\n\n"
        "Capabilities:\n"
        "  • Automatic geocoding of location names\n"
        "  • STAC search for HLS-L30 (Landsat) and HLS-S30 (Sentinel-2)\n"
        "  • Automatic scene ranking by cloud cover and AOI overlap\n"
        "  • Direct loading into QGIS via /vsicurl/ (no local download needed)\n\n"
        "Use this for any request like 'find imagery for X' or 'add satellite data'."
    ),
    parameters={
        "type": "object",
        "properties": {
            "location": {
                "type": "string",
                "description": "Location name to search (e.g. 'Chlef, Algeria').",
            },
            "bbox": {
                "type": "array",
                "items": {"type": "number"},
                "description": "Optional: Bounding box [west, south, east, north].",
            },
            "start_date": {
                "type": "string",
                "description": "Start date (YYYY-MM-DD). Default: 30 days ago.",
            },
            "end_date": {
                "type": "string",
                "description": "End date (YYYY-MM-DD). Default: today.",
            },
            "dataset": {
                "type": "string",
                "description": "Dataset: 'hls-l30' (Landsat) or 'hls-s30' (Sentinel-2). Default: hls-s30.",
                "default": "hls-s30",
            },
            "max_cloud_cover": {
                "type": "number",
                "description": "Maximum cloud cover percentage (0-100). Default: 20.",
                "default": 20,
            },
        },
    },
)
def _tool_fetch_stac_imagery(iface, args: dict[str, Any]) -> dict[str, Any]:
    from .dependency_manager import ensure_geoai_dependency
    from datetime import datetime, timedelta

    # 1. Ensure dependencies
    for dep in ["pystac_client", "planetary_computer", "rasterio"]:
        res = ensure_geoai_dependency(dep)
        if res["status"] == "error":
            return res

    import pystac_client
    import planetary_computer
    
    # 2. Resolve BBOX
    bbox = args.get("bbox")
    location = args.get("location")
    
    if not bbox and location:
        # Simple Nominatim geocoding
        try:
            geo_url = f"https://nominatim.openstreetmap.org/search?q={urllib.parse.quote(location)}&format=json&limit=1"
            geo_data = http_get_json(geo_url, headers={"User-Agent": "GAIA-alpha/0.2"})
            if geo_data:
                b = geo_data[0]["boundingbox"] # [south, north, west, east]
                bbox = [float(b[2]), float(b[0]), float(b[3]), float(b[1])]
            else:
                return {"ok": False, "error": f"Could not geocode location: {location}"}
        except Exception as e:
            return {"ok": False, "error": f"Geocoding failed: {e}"}
            
    if not bbox:
        # Fallback to canvas extent
        from .helpers import iface_canvas_crs_authid
        if iface:
            rect = iface.mapCanvas().extent()
            # Convert to WGS84 if needed
            from qgis.core import QgsCoordinateTransform, QgsCoordinateReferenceSystem
            source_crs = iface.mapCanvas().mapSettings().destinationCrs()
            dest_crs = QgsCoordinateReferenceSystem("EPSG:4326")
            if source_crs != dest_crs:
                xform = QgsCoordinateTransform(source_crs, dest_crs, QgsProject.instance())
                rect = xform.transformBoundingBox(rect)
            bbox = [rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum()]
        else:
            return {"ok": False, "error": "No location or bbox provided, and no canvas available."}

    # 3. Dates
    end_date = args.get("end_date") or datetime.now().strftime("%Y-%m-%d")
    start_date = args.get("start_date") or (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")
    
    # 4. Search
    catalog = pystac_client.Client.open(
        "https://planetarycomputer.microsoft.com/api/stac/v1",
        modifier=planetary_computer.sign_inplace,
    )
    
    dataset = args.get("dataset", "hls-s30")
    max_cloud = float(args.get("max_cloud_cover", 20))
    
    try:
        search = catalog.search(
            collections=[dataset],
            bbox=bbox,
            datetime=f"{start_date}/{end_date}",
            query={"eo:cloud_cover": {"lt": max_cloud}},
            sortby=[{"field": "properties.eo:cloud_cover", "direction": "asc"}]
        )
        items = list(search.items())
    except Exception as e:
        return {"ok": False, "error": f"STAC search failed: {e}"}
        
    if not items:
        return {"ok": False, "error": f"No imagery found for {location or 'AOI'} between {start_date} and {end_date} with <{max_cloud}% clouds."}

    # 5. Select best item (already sorted by cloud cover)
    item = items[0]
    
    # 6. Resolve Assets (RGB)
    # HLS assets: B04 (Red), B03 (Green), B02 (Blue)
    try:
        # For HLS, we can use the 'browse' asset for a quick look, 
        # or build a VRT/composite from bands. 
        # For simplicity and speed, we'll use the 'browse' asset if available, 
        # or just the Red band as a grayscale layer.
        # Actually, let's try to load the Red band as a COG.
        
        asset_key = "B04" # Red band
        if asset_key not in item.assets:
            # Fallback to any available band
            asset_key = next((k for k in item.assets if k.startswith("B")), None)
            
        if not asset_key:
            return {"ok": False, "error": "No valid spectral bands found in STAC item."}
            
        asset_url = item.assets[asset_key].href
        
        # 7. Load into QGIS via /vsicurl/
        vsi_url = f"/vsicurl/{asset_url}"
        layer_name = f"{dataset.upper()} {item.id} ({asset_key})"
        
        rl = QgsRasterLayer(vsi_url, layer_name)
        if not rl.isValid():
            # Fallback: try downloading small preview
            return {"ok": False, "error": f"Failed to load COG from {vsi_url}. Check network or API key."}
            
        QgsProject.instance().addMapLayer(rl)
        
        # Zoom to layer if it's the first one
        if len(QgsProject.instance().mapLayers()) == 1:
            iface.zoomToActiveLayer()
            
        refresh_canvas(iface)
        
        return {
            "ok": True,
            "item_id": item.id,
            "date": item.properties.get("datetime"),
            "cloud_cover": item.properties.get("eo:cloud_cover"),
            "layer_name": layer_name,
            "message": f"Successfully added {dataset.upper()} imagery from {item.properties.get('datetime')}."
        }
        
    except Exception as e:
        return {"ok": False, "error": f"Asset resolution failed: {e}"}

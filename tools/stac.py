"""Bounded Planetary Computer HLS search and local, reproducible raster output."""

from __future__ import annotations

import datetime as dt
import json
import math
import urllib.parse
from osgeo import ogr, gdal
from .helpers import http_get_json

_BASE = "https://planetarycomputer.microsoft.com/api"
_COLLECTIONS = {
    "hls-l30": "hls2-l30",
    "hls-s30": "hls2-s30",
    "hls2-l30": "hls2-l30",
    "hls2-s30": "hls2-s30",
}
_LIMIT = 50


def _coverage(item, region):
    geometry = ogr.CreateGeometryFromJson(json.dumps(item["geometry"]))
    if geometry is None or not geometry.IsValid():
        return 0
    overlap = region.Intersection(geometry)
    return overlap.GetArea() / region.GetArea() if overlap and overlap.GetDimension() == 2 else 0


def find_scene(bbox, args):
    if len(bbox) != 4:
        raise ValueError("Supply west, south, east, north")
    west, south, east, north = map(float, bbox)
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ValueError("Invalid WGS84 bounds")
    region = ogr.CreateGeometryFromWkt(
        f"POLYGON(({west} {south},{east} {south},{east} {north},{west} {north},{west} {south}))"
    )
    end = dt.date.fromisoformat(args["end_date"]) if args.get("end_date") else dt.date.today()
    start = (
        dt.date.fromisoformat(args["start_date"])
        if args.get("start_date")
        else end - dt.timedelta(days=30)
    )
    clouds = float(args.get("max_cloud_cover", 20))
    collection = _COLLECTIONS.get(args.get("dataset", "hls2-s30"))
    if start > end or not 0 <= clouds <= 100 or not collection:
        raise ValueError("Check date range, HLS collection and cloud percentage")
    params = {
        "collections": collection,
        "bbox": ",".join(map(str, (west, south, east, north))),
        "datetime": f"{start}T00:00:00Z/{end}T23:59:59Z",
        "limit": _LIMIT,
        "query": json.dumps({"eo:cloud_cover": {"lte": clouds}}),
    }
    response = http_get_json(f"{_BASE}/stac/v1/search?" + urllib.parse.urlencode(params))
    band = args.get("band", "B04")
    candidates = []
    for item in response.get("features", [])[:_LIMIT]:
        if band not in item.get("assets", {}):
            continue
        cloud = item.get("properties", {}).get("eo:cloud_cover")
        if cloud is None or not 0 <= float(cloud) <= clouds:
            continue
        fraction = _coverage(item, region)
        if math.isfinite(fraction) and fraction > 0:
            candidates.append((fraction, float(cloud), item))
    if not candidates:
        raise ValueError(f"No matching {collection} scene with {band} in the first {_LIMIT} results")
    fraction, cloud, item = max(candidates, key=lambda row: (round(row[0], 6), -row[1]))
    return {
        "item_id": item["id"],
        "dataset": collection,
        "date": item["properties"].get("datetime"),
        "band": band,
        "cloud_cover": cloud,
        "aoi_coverage": round(fraction, 6),
        "href": item["assets"][band]["href"],
    }


def fetch_band(bbox, args, path, cancelled):
    scene = find_scene(bbox, args)
    if cancelled.is_set():
        raise InterruptedError("Cancelled")
    url = _BASE + "/sas/v1/sign?" + urllib.parse.urlencode({"href": scene.pop("href")})
    signed = http_get_json(url)["href"]
    # Materialize only the chosen band. The project must not depend on an expiring URL.
    try:
        gdal.PushErrorHandler("CPLQuietErrorHandler")
        source = "/vsicurl?max_retry=1&timeout=45&url=" + urllib.parse.quote(signed, safe="")
        output = gdal.Translate(
            path,
            source,
            format="GTiff",
            creationOptions=["COMPRESS=DEFLATE"],
            callback=lambda *_: int(not cancelled.is_set()),
        )
        if output is None or output.RasterCount != 1 or not output.GetProjection():
            raise ValueError("Invalid or ungeoreferenced band")
        output.FlushCache()
        output = None
    except Exception:
        raise ValueError(f"Failed to read {scene['band']} for {scene['item_id']}") from None
    finally:
        gdal.PopErrorHandler()
    return scene

"""File-only GDAL conversions, suitable for the background executor."""

from __future__ import annotations

import math
import os
from osgeo import gdal, ogr, osr


def _raster(path):
    dataset = gdal.Open(path)
    if dataset is None or dataset.RasterCount < 1:
        raise ValueError(f"Unreadable raster {path}")
    return dataset


def _grid(dataset):
    transform = dataset.GetGeoTransform(can_return_null=True)
    projection = dataset.GetProjection()
    if not transform or not projection:
        raise ValueError("Input raster must have an affine transform and a CRS")
    return transform, projection


def write_render(png, path, bounds, wkt):
    """Write the map renderer's actual visible extent, including aspect ratio padding."""
    source = _raster(png)
    left, bottom, right, top = bounds
    if not wkt or right <= left or top <= bottom:
        raise ValueError("Missing canvas extent or CRS")
    output = gdal.Translate(
        path,
        source,
        format="GTiff",
        bandList=[1, 2, 3],
        outputBounds=[left, top, right, bottom],
        outputSRS=wkt,
        creationOptions=["COMPRESS=DEFLATE"],
    )
    if output is None:
        raise ValueError("Could not write georeferenced canvas")
    output.FlushCache()
    output = None
    _grid(_raster(path))
    os.remove(png)
    return path


def _polygons(path, wkt, fields):
    reference = osr.SpatialReference()
    if reference.ImportFromWkt(wkt) != 0:
        raise ValueError("Invalid raster CRS")
    reference.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    data = ogr.GetDriverByName("GPKG").CreateDataSource(path)
    if data is None:
        raise ValueError("Could not create output GeoPackage")
    layer = data.CreateLayer("detections", reference, ogr.wkbPolygon)
    for name, kind in fields:
        if layer.CreateField(ogr.FieldDefn(name, kind)) != 0:
            raise ValueError(f"Failed creating field {name}")
    return data, layer


def boxes_to_vector(source, predictions, path):
    dataset = _raster(source)
    transform, wkt = _grid(dataset)
    records = predictions.get("predictions", {}).get("records")
    if not isinstance(records, list):
        raise ValueError("DeepForest returned no prediction table")
    if not records:
        return 0
    data, layer = _polygons(path, wkt, [("label", ogr.OFTString), ("score", ogr.OFTReal)])
    if layer.StartTransaction() != 0:
        raise ValueError("Cannot open detection transaction")
    try:
        for row in records:
            x1, y1, x2, y2 = [float(row[k]) for k in ("xmin", "ymin", "xmax", "ymax")]
            if not all(math.isfinite(v) for v in (x1, y1, x2, y2)):
                raise ValueError("Nonfinite detection coordinates")
            if not (0 <= x1 < x2 <= dataset.RasterXSize and 0 <= y1 < y2 <= dataset.RasterYSize):
                raise ValueError("Detection outside the source pixel grid")
            ring = ogr.Geometry(ogr.wkbLinearRing)
            for x, y in ((x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)):
                ring.AddPoint_2D(*gdal.ApplyGeoTransform(transform, x, y))
            polygon = ogr.Geometry(ogr.wkbPolygon)
            polygon.AddGeometry(ring)
            feature = ogr.Feature(layer.GetLayerDefn())
            feature.SetGeometry(polygon)
            feature.SetField("label", str(row.get("label", "tree")))
            if row.get("score") is not None:
                feature.SetField("score", float(row["score"]))
            if layer.CreateFeature(feature) != 0:
                raise ValueError("Could not write detection")
        if layer.CommitTransaction() != 0:
            raise ValueError("Could not commit detections")
    except Exception:
        layer.RollbackTransaction()
        raise
    return layer.GetFeatureCount()


def mask_to_vector(source, mask, path):
    """Only copy a source grid onto an ungeoreferenced same-size mask."""
    original = _raster(source)
    transform, wkt = _grid(original)
    prediction = _raster(mask)
    if (original.RasterXSize, original.RasterYSize) != (prediction.RasterXSize, prediction.RasterYSize):
        raise ValueError("Prediction dimensions differ from the input raster")
    if prediction.GetProjection() and not original.GetSpatialRef().IsSame(prediction.GetSpatialRef()):
        raise ValueError("Prediction CRS differs from the input raster")
    actual = prediction.GetGeoTransform(can_return_null=True)
    if actual and not all(
        math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-9) for a, b in zip(transform, actual)
    ):
        raise ValueError("Prediction is not aligned to the input pixel grid")
    if not actual or not prediction.GetProjection():
        prediction = None
        prediction = gdal.Open(mask, gdal.GA_Update)
        if prediction is None or prediction.SetGeoTransform(transform) or prediction.SetProjection(wkt):
            raise ValueError("Unable to restore the mask's spatial reference")
        prediction.FlushCache()
    data, layer = _polygons(path, wkt, [("class_id", ogr.OFTInteger64)])
    band = prediction.GetRasterBand(1)
    # Polygonize the actual mask, excluding the zero background. Drop explicit NoData.
    if gdal.Polygonize(band, band.GetMaskBand(), layer, 0, []) != 0:
        raise ValueError("Cannot polygonize the prediction")
    nodata = band.GetNoDataValue()
    excluded = {0}
    if nodata is not None and math.isfinite(nodata):
        excluded.add(int(nodata))
    for value in excluded:
        data.ExecuteSQL(f'DELETE FROM "detections" WHERE class_id = {value}')
    # GeoPackage does not shrink its saved extent when boundary features are removed.
    layer.SyncToDisk()
    data.ExecuteSQL("RECOMPUTE EXTENT ON detections")
    return layer.GetFeatureCount()

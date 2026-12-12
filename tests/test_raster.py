import json
import threading
from urllib.parse import parse_qs, urlparse

import pytest
from osgeo import gdal
from qgis.core import (
    QgsProcessingContext,
    QgsProcessingException,
    QgsProcessingFeedback,
    QgsProject,
    QgsCoordinateReferenceSystem,
)

from ..scripts.kriging_analysis import KrigingAnalysisAlgorithm
from ..tools import execute_tool, stac, processing_tools


def test_stac_bounded_coverage_before_clouds_and_legacy_name(monkeypatch):
    def item(name, right, clouds, band="B04"):
        return {
            "id": name,
            "properties": {"eo:cloud_cover": clouds},
            "assets": {band: {"href": "https://example.org/fixture"}},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[0, 0], [right, 0], [right, 1], [0, 1], [0, 0]]],
            },
        }

    rows = [
        item("partial", 0.2, 0),
        item("cloudier", 1, 12),
        item("winner", 1, 4),
        item("no red", 1, 0, "B03"),
    ] + [item("small", 0.1, 1)] * 46
    rows.append(item("beyond limit", 1, 0))

    def response(url):
        params = parse_qs(urlparse(url).query)
        assert params["collections"] == ["hls2-l30"]
        assert params["limit"] == ["50"]
        assert params["datetime"][0].endswith("2026-04-30T23:59:59Z")
        return {"features": rows}

    monkeypatch.setattr(stac, "http_get_json", response)
    args = {"dataset": "hls-l30", "end_date": "2026-04-30"}
    scene = stac.find_scene([0, 0, 1, 1], args)
    assert scene["item_id"] == "winner" and scene["aoi_coverage"] == 1
    with pytest.raises(ValueError, match="No matching"):
        stac.find_scene([0, 0, 1, 1], dict(args, band="missing"))
    with pytest.raises(ValueError, match="bounds"):
        stac.find_scene([1, 1, 0, 0], args)


def test_stac_load_and_describe_local_band(make_raster, monkeypatch):
    image = make_raster(bands=1)
    main = threading.get_ident()
    source = image.source()

    def download(bbox, args, path, cancelled):
        assert threading.get_ident() != main
        assert not cancelled.is_set()
        ds = gdal.Translate(path, source)
        assert ds
        return {"dataset": "hls2-s30", "item_id": "fixture", "band": args["band"]}

    monkeypatch.setattr(stac, "fetch_band", download)
    response = json.loads(
        execute_tool("geoai_fetch_satellite_imagery", {"bbox": [1, 1, 2, 2], "band": "B03"}, None)
    )
    assert response["ok"] and "B03" in response["layer_name"], response
    assert QgsProject.instance().mapLayer(response["layer_id"]).bandCount() == 1
    assert response["path"] != source


@pytest.mark.parametrize("operation", ["raster_calculator", "warp_raster", "clip_raster"])
def test_repeated_raster_runs_do_not_collide(operation, make_layer, make_raster, tool):
    image = make_raster()
    if operation == "raster_calculator":
        args = {"layers": [image.id()], "expression": '"scene@1" + 10'}
    elif operation == "warp_raster":
        args = {"raster_layer": image.id(), "target_crs": "EPSG:3857"}
    else:
        mask = make_layer(
            "mask",
            "Polygon",
            ["Polygon ((500010 4099950,500010 4099980,500040 4099980,500040 4099950,500010 4099950))"],
        )
        args = {"raster_layer": image.id(), "mask_layer": mask.id()}
    first, second = (tool(operation, **args) for _ in range(2))
    assert first["path"] != second["path"]
    assert first["layer_id"] != second["layer_id"]
    assert first["crs"] == ("EPSG:3857" if operation == "warp_raster" else "EPSG:32631")
    ds = gdal.Open(first["path"])
    assert ds and ds.RasterCount
    if operation == "raster_calculator":
        assert ds.GetRasterBand(1).ReadAsArray()[0, 0] == pytest.approx(50)
    if operation == "clip_raster":
        assert ds.RasterXSize < 32


def test_raster_ignores_false_success(make_raster, monkeypatch, tool):
    image = make_raster()
    monkeypatch.setattr(
        processing_tools, "run_processing", lambda *args, **kw: {"OUTPUT": "absent.tif"}
    )
    result = tool("warp_raster", False, raster_layer=image.id(), target_crs="EPSG:3857")
    assert "no raster file" in result["error"]


def test_kriging_reports_failed_gdal_write(tmp_path, monkeypatch):
    import numpy as np

    monkeypatch.setattr(gdal, "Translate", lambda *args, **kwargs: None)
    with pytest.raises(QgsProcessingException, match="Failed to create"):
        KrigingAnalysisAlgorithm.write_grid(
            str(tmp_path / "bad.tif"),
            np.ones((3, 3)),
            0,
            3,
            1,
            QgsCoordinateReferenceSystem("EPSG:32631"),
        )
    assert not (tmp_path / "bad.asc").exists()


def test_kriging_outputs_match_cells(make_layer, tmp_path):
    pytest.importorskip("pykrige")
    points = make_layer(
        "samples",
        "Point",
        [f"Point ({x} {y})" for x in (5, 15, 25) for y in (5, 15, 25)],
        fields="&field=value:double",
    )
    assert points.dataProvider().changeAttributeValues(
        {
            f.id(): {0: f.geometry().asPoint().x() + f.geometry().asPoint().y()}
            for f in points.getFeatures()
        }
    )
    alg = KrigingAnalysisAlgorithm()
    alg.initAlgorithm()
    context = QgsProcessingContext()
    context.setProject(QgsProject.instance())
    paths = {"OUTPUT_RASTER": str(tmp_path / "values.tif"), "OUTPUT_ERROR": str(tmp_path / "error.tif")}
    params = {
        "INPUT_LAYER": points,
        "INPUT_FIELD": "value",
        "OUTPUT_CELLSIZE": 10,
        "OUTPUT_EXTENT": "0,30,0,30 [EPSG:32631]",
        "INCLUDE_ERROR": True,
        **paths,
    }
    assert alg.processAlgorithm(params, context, QgsProcessingFeedback()) == paths
    for key, path in paths.items():
        ds = gdal.Open(path)
        assert ds and ds.GetDriver().ShortName == "GTiff"
        assert ds.GetSpatialRef().GetAuthorityCode(None) == "32631"
        assert ds.GetGeoTransform() == pytest.approx((0, 10, 0, 30, 0, -10))
        values = ds.GetRasterBand(1).ReadAsArray()
        assert values.shape == (3, 3)
        assert values[0, 0] == pytest.approx(30 if key == "OUTPUT_RASTER" else 0, abs=1e-5)
        assert values[2, 0] == pytest.approx(10 if key == "OUTPUT_RASTER" else 0, abs=1e-5)

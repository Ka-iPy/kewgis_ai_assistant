"""Test actual QGIS registration and GDAL conversions with deterministic worker replies."""

import json
import threading
from unittest.mock import Mock, create_autospec

import pytest
from osgeo import gdal
from qgis.PyQt.QtCore import QSize
from qgis.core import QgsMapSettings, QgsProject

from .. import geoai_core as bridge
from ..geoai_core import inference, outputs
from ..tools import execute_tool, dependency_manager


@pytest.fixture(autouse=True)
def available(monkeypatch):
    monkeypatch.setattr(
        bridge, "capabilities", lambda: {m: [] for m in dependency_manager.REQUIREMENTS}
    )


def run(tool, layer, expect=True, **kwargs):
    data = json.loads(execute_tool("geoai_" + tool, {"layer_name": layer.id(), **kwargs}, None))
    assert data["ok"] is expect, data
    return data


def create_mask(path, unique=True, width=32, grid=None):
    assert unique
    ds = gdal.GetDriverByName("GTiff").Create(path, width, 32, 1, gdal.GDT_Byte)
    if grid:
        ds.SetGeoTransform(grid)
    band = ds.GetRasterBand(1)
    band.SetNoDataValue(255)
    band.Fill(0)
    band.WriteRaster(10, 20, 2, 2, bytes([1, 1, 1, 1]))
    band.WriteRaster(0, 0, 1, 1, bytes([255]))
    ds = None


@pytest.mark.parametrize("rotation", [0, 0.25])
def test_transform_all_corners_and_register(make_raster, monkeypatch, rotation):
    grid = (500000, 2, rotation, 4100000, rotation, -2)
    image = make_raster(grid=grid)
    factory = create_autospec(inference.DeepForestSubprocessClient)
    client = factory.return_value
    client.predict_subprocess.return_value = {
        "predictions": {
            "records": [
                {"xmin": 10, "ymin": 20, "xmax": 12, "ymax": 22, "label": "tree", "score": 0.95}
            ]
        }
    }
    monkeypatch.setattr(inference, "DeepForestSubprocessClient", factory)
    result = run("detect_trees", image)
    layer = QgsProject.instance().mapLayer(result["layer_id"])
    assert layer.crs() == image.crs()
    feature = next(layer.getFeatures())
    assert feature["score"] == pytest.approx(0.95)
    corners = {(p.x(), p.y()) for p in feature.geometry().asPolygon()[0]}
    assert corners == {tuple(gdal.ApplyGeoTransform(grid, x, y)) for x in (10, 12) for y in (20, 22)}
    assert (500020 + 20 * rotation, 4099960 + 10 * rotation) in corners
    client.close.assert_called_once()


def test_canvas_single_image_no_overlays(make_raster):
    layer = make_raster(bands=3)
    overlay = make_raster("overlay", bands=1)
    settings = QgsMapSettings()
    settings.setLayers([overlay, layer])
    settings.setDestinationCrs(layer.crs())
    settings.setExtent(layer.extent())
    settings.setOutputSize(QSize(64, 32))
    iface = Mock()
    iface.mapCanvas.return_value.mapSettings.return_value = settings
    path = bridge.export_canvas_to_raster(iface, layer)
    ds = gdal.Open(path)
    assert ds.GetSpatialRef().GetAuthorityCode(None) == "32631"
    assert ds.RasterCount == 3
    assert ds.GetGeoTransform() == pytest.approx((499968, 2, 0, 4100000, 0, -2))
    assert [ds.GetRasterBand(i).ReadRaster(30, 10, 1, 1)[0] for i in range(1, 4)] == [40, 80, 120]


def test_sam_exports_before_close_and_requires_prompt(monkeypatch, make_raster):
    image = make_raster()
    factory = create_autospec(inference.SamGeoSubprocessClient)
    client = factory.return_value
    monkeypatch.setattr(inference, "SamGeoSubprocessClient", factory)
    assert "prompt" in run("segment", image, False)["error"]
    factory.assert_not_called()
    client.generate_masks.return_value = {"mask_count": 1}
    client.save_masks.side_effect = create_mask
    result = run("segment", image, prompt="rooftops")
    assert [m[0] for m in client.method_calls] == [
        "initialize",
        "set_image",
        "generate_masks",
        "save_masks",
        "close",
    ]
    client.generate_masks.assert_called_once_with(prompt="rooftops")
    layer = QgsProject.instance().mapLayer(result["layer_id"])
    feature = next(layer.getFeatures())
    assert layer.featureCount() == result["features"] == 1
    assert feature["class_id"] == 1
    assert feature.geometry().area() == pytest.approx(16)
    assert layer.extent().xMinimum() == pytest.approx(500020)
    assert layer.extent().yMaximum() == pytest.approx(4099960)


def test_sam_empty_error_and_missing_output(monkeypatch, make_raster):
    image = make_raster()
    factory = create_autospec(inference.SamGeoSubprocessClient)
    client = factory.return_value
    monkeypatch.setattr(inference, "SamGeoSubprocessClient", factory)
    client.generate_masks.return_value = {"mask_count": 0}
    result = run("segment", image, prompt="roofs")
    assert result["no_detections"] and "layer_id" not in result
    client.save_masks.assert_not_called()
    client.generate_masks.return_value = {"mask_count": 3}
    run("segment", image, False, prompt="houses")
    client.initialize.side_effect = RuntimeError("worker unavailable")
    run("segment", image, False, prompt="trees")
    assert client.close.call_count == 3
    assert len(QgsProject.instance().mapLayers()) == 1


@pytest.mark.parametrize("model", ["segmentation", "instance_segmentation", "water_segmentation"])
def test_task_model_arguments_and_real_output(model, monkeypatch, make_raster, tmp_path):
    image = make_raster()
    weights = tmp_path / "trained.pth"
    weights.touch()
    water = model == "water_segmentation"
    main_thread = threading.get_ident()
    expected = {"segmentation": "semantic_segmentation", "water_segmentation": "segment_water"}.get(
        model, model
    )

    def task(action, params, on_started):
        assert threading.get_ident() != main_thread
        assert action == expected and callable(on_started)
        if water:
            assert params["band_order"] == [1, 2, 3, 4]
        else:
            assert params["model_path"] == str(weights)
        key = "output_raster" if water else "output_path"
        create_mask(params[key])
        return {key: params[key]}

    monkeypatch.setattr(inference, "run_geoai_task", task)
    if water:
        run("detect_water", image, False, band_order=[1, 2, 3, 3])
        run("detect_water", make_raster("rgb", 3), False, band_order="naip")
        result = run("detect_water", image, band_order=[1, 2, 3, 4])
    else:
        run("segment", image, False, model=model)
        result = run("segment", image, model=model, model_path=str(weights))
    assert result["features"] == 1
    assert QgsProject.instance().mapLayer(result["layer_id"]).crs() == image.crs()


def test_vlm_returns_only_real_answers(monkeypatch, make_raster):
    image = make_raster()
    factory = create_autospec(inference.MoondreamSubprocessClient)
    client = factory.return_value
    monkeypatch.setattr(inference, "MoondreamSubprocessClient", factory)
    client.query.return_value = {"answer": "A river"}
    assert run("vlm_query", image, prompt="What is visible?")["answer"] == "A river"
    client.query.return_value = {}
    run("vlm_query", image, False, prompt="Anything else?")
    assert client.close.call_count == 2


def test_refuse_misaligned_output(make_raster, tmp_path):
    layer = make_raster()
    mask = str(tmp_path / "mask.tif")
    out = str(tmp_path / "out.gpkg")
    create_mask(mask, width=31)
    with pytest.raises(ValueError, match="dimensions"):
        outputs.mask_to_vector(layer.source(), mask, out)
    create_mask(mask, grid=(0, 1, 0, 0, 0, -1))
    with pytest.raises(ValueError, match="aligned"):
        outputs.mask_to_vector(layer.source(), mask, out)
    with pytest.raises(ValueError, match="vector file"):
        bridge._publish(out, "missing", {"features": 4}, "samgeo")

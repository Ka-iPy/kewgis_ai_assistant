"""Run against an isolated QGIS prefix, with no user layers or live services."""

import os
import json

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qgis.core import QgsApplication, QgsProject, QgsFeature, QgsGeometry, QgsVectorLayer


@pytest.fixture(scope="session", autouse=True)
def app(tmp_path_factory):
    if os.getenv("QGIS_PREFIX_PATH"):
        QgsApplication.setPrefixPath(os.environ["QGIS_PREFIX_PATH"], True)
    application = QgsApplication([], True, str(tmp_path_factory.mktemp("profile")))
    application.initQgis()
    from processing.core.Processing import Processing

    Processing.initialize()
    yield application
    application.processEvents()
    application.exitQgis()


@pytest.fixture(autouse=True)
def clean_project(app):
    from ..tools.state import tracker

    tracker.clear()
    yield
    tracker.clear()
    QgsProject.instance().clear()
    app.processEvents()


@pytest.fixture
def make_layer():
    def create(name, kind="Point", wkts=(), crs=32631, fields=""):
        layer = QgsVectorLayer(f"{kind}?crs=EPSG:{crs}{fields}", name, "memory")
        assert layer.isValid()
        rows = []
        for wkt in wkts:
            f = QgsFeature(layer.fields())
            f.setGeometry(QgsGeometry.fromWkt(wkt))
            rows.append(f)
        if rows:
            assert layer.dataProvider().addFeatures(rows)[0]
        layer.updateExtents()
        QgsProject.instance().addMapLayer(layer)
        return layer

    return create


@pytest.fixture
def tool():
    from ..tools import execute_tool

    def run(name, expect=True, **kwargs):
        result = json.loads(execute_tool("qgis_" + name, kwargs, None))
        assert result["ok"] is expect, result
        return result

    return run


@pytest.fixture
def make_raster(tmp_path):
    """Tiny real images, with independent bands and a known projected grid."""
    from osgeo import gdal, osr
    from qgis.core import QgsRasterLayer

    def create(name="scene", bands=4, grid=(500000, 2, 0, 4100000, 0, -2)):
        path = str(tmp_path / (name + ".tif"))
        ds = gdal.GetDriverByName("GTiff").Create(path, 32, 32, bands, gdal.GDT_Byte)
        ref = osr.SpatialReference()
        ref.ImportFromEPSG(32631)
        ds.SetProjection(ref.ExportToWkt())
        ds.SetGeoTransform(grid)
        for i in range(1, bands + 1):
            ds.GetRasterBand(i).Fill(i * 40)
        ds = None
        layer = QgsRasterLayer(path, name)
        assert layer.isValid()
        QgsProject.instance().addMapLayer(layer)
        return layer

    return create

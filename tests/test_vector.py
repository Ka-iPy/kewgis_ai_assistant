import pytest
from qgis.core import (
    QgsProject,
    QgsVectorLayer,
    QgsVectorFileWriter,
    QgsProcessingFeedback,
    QgsProcessingContext,
    QgsProcessingException,
    QgsFeature,
    QgsGeometry,
)

POINT = "POINT(3 35)"


def add(tool, layer, wkt=POINT, expect=True):
    return tool("add_wkt_features", layer_name=layer.id(), features=[{"wkt": wkt}], expect=expect)


@pytest.mark.parametrize("on_disk", [False, True])
def test_exact_undo(tool, make_layer, tmp_path, on_disk):
    layer = make_layer("features", wkts=[POINT])
    if on_disk:
        path = str(tmp_path / "points.gpkg")
        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName = "GPKG"
        status = QgsVectorFileWriter.writeAsVectorFormatV3(
            layer, path, QgsProject.instance().transformContext(), options
        )
        assert status[0] == QgsVectorFileWriter.NoError
        layer = QgsVectorLayer(path, "points", "ogr")
        assert layer.isValid()
        QgsProject.instance().addMapLayer(layer)
    original = set(layer.allFeatureIds())
    result = add(tool, layer)
    assert set(result["feature_ids"]) == set(layer.allFeatureIds()) - original
    layer.setName("Renamed")
    tool("revert_last_action")
    assert set(layer.allFeatureIds()) == original
    assert not layer.isEditable()


def test_existing_session_and_retry(tool, make_layer):
    layer = make_layer("edits", fields="&field=label:string")
    assert layer.startEditing()
    manual = QgsFeature(layer.fields())
    manual.setGeometry(QgsGeometry.fromWkt(POINT))
    assert layer.addFeature(manual)
    add(tool, layer)
    assert layer.changeAttributeValue(manual.id(), 0, "manual")
    tool("revert_last_action", expect=False)
    layer.undoStack().undo()
    tool("revert_last_action")
    assert layer.isEditable() and layer.featureCount() == 1
    assert layer.getFeature(manual.id()).isValid()
    add(tool, layer, "POLYGON EMPTY", expect=False)
    assert layer.isEditable() and layer.featureCount() == 1
    layer.rollBack()


def test_ambiguous_name_and_replaced_rows(tool, make_layer):
    a = make_layer("roads", fields="&field=n:integer")
    b = make_layer("ROADS")
    tool("delete_layer", layer_name="roads", expect=False)
    row = add(tool, a)["feature_ids"][0]
    assert a.dataProvider().changeAttributeValues({row: {0: 4}})
    tool("revert_last_action", expect=False)
    assert a.featureCount() == 1 and b.featureCount() == 0


def test_coordinates_sparse_ids_and_cancel(tool, make_layer):
    layer = make_layer("sparse", wkts=[f"POINT({i} 9)" for i in range(1, 43)], fields="&field=X:double")
    assert layer.dataProvider().deleteFeatures([i for i in range(1, 43) if i not in (1, 7, 42)])
    params = {"INPUT": layer, "MODIFY": True, "CALCULATE_XY": True}
    tool("run_arcgeek_tool", algorithm="coordinate", parameters=params, expect=False)
    assert "Y" not in layer.fields().names()
    params["OVERWRITE_FIELDS"] = True
    tool("run_arcgeek_tool", algorithm="coordinate", parameters=params)
    assert [(f.id(), f["X"], f["Y"]) for f in layer.getFeatures()] == [
        (1, 1, 9),
        (7, 7, 9),
        (42, 42, 9),
    ]
    assert layer.startEditing()
    assert layer.changeAttributeValue(1, 0, 999)
    from ..scripts.coordinate_algorithm import CoordinateCalculatorAlgorithm

    alg = CoordinateCalculatorAlgorithm()
    alg.initAlgorithm()
    feedback = QgsProcessingFeedback()
    feedback.progressChanged.connect(lambda _: feedback.cancel())
    with pytest.raises(QgsProcessingException):
        alg.processAlgorithm(params, QgsProcessingContext(), feedback)
    assert layer.isEditable() and layer.getFeature(1)["X"] == 999
    layer.rollBack()


@pytest.mark.parametrize(
    "kind,algorithm,wkt",
    [
        ("LineString", "line", "LINESTRING(0 0, 0.01 0)"),
        ("Polygon", "polygon", "POLYGON((0 0,0.01 0,0.01 0.01,0 0.01,0 0))"),
    ],
)
def test_ellipsoid_and_empty_selection(tool, make_layer, kind, algorithm, wkt):
    layer = make_layer("geo", kind, [wkt], crs=4326)
    params = {"INPUT": layer, "CALCULATION_METHOD": 1, "UPDATE_EXISTING": True, "OUTPUT": "memory:"}
    tool(
        "run_arcgeek_tool",
        algorithm=algorithm,
        parameters=dict(params, SELECTED_ONLY=True),
        expect=False,
    )
    assert not layer.fields().names()
    tool("run_arcgeek_tool", algorithm=algorithm, parameters=params)
    values = next(layer.getFeatures()).attributes()
    if kind == "LineString":
        assert values[0] == pytest.approx(1113.19, abs=0.1)
    else:
        assert values[0] == pytest.approx(1230907, rel=0.001)
        assert values[1] == pytest.approx(4437.88, abs=0.1)


def test_processing_and_metrics(tool, make_layer):
    pt = make_layer("p", wkts=[POINT], crs=4326, fields="&field=attr:string")
    result = tool("buffer_layer", layer_name="p", distance=100)
    area = QgsProject.instance().mapLayer(result["layer_id"])
    assert area.crs() == pt.crs()
    assert result["measurement_crs"] == "EPSG:32631"
    out = tool("intersection", layer_a="p", layer_b="buffer")
    assert out["features"] == 1
    result = QgsProject.instance().mapLayer(out["layer_id"])
    assert result.geometryType() == pt.geometryType() and "attr" in result.fields().names()
    tool("point_density", layer_name="buffer", point_layer="p")
    assert next(area.getFeatures())["pt_den"] == pytest.approx(1 / 31416, rel=0.01)
    tool(
        "point_density",
        layer_name="buffer",
        point_layer="p",
        output_field="buffered",
        search_radius=100,
    )
    assert next(area.getFeatures())["buffered"] == pytest.approx(1 / 125664, rel=0.02)


def test_nearest_uses_shape_and_actual_crs(tool, make_layer):
    source = make_layer("line", "LineString", ["LINESTRING(500000 0,500100 0)"])
    make_layer("geographic", wkts=["POINT(3 0)", "POINT(3.00045 0.00005)"], crs=4326)
    tool("safe_nearest_join", source_layer="line", target_layer="geographic")
    assert next(source.getFeatures())["nearest_dist"] == pytest.approx(0, abs=1e-4)
    make_layer("empty")
    tool("nearest_join", source_layer="line", target_layer="empty", field_name="d", expect=False)
    assert "d" not in source.fields().names()


def test_field_calculations_and_invalid_expression(tool, make_layer):
    layer = make_layer("values", wkts=[POINT])
    tool(
        "add_field_and_calculate",
        layer_name="values",
        field_name="bad",
        expression='"missing"+1',
        expect=False,
    )
    assert not layer.fields().names() and not layer.isEditable()
    tool("add_field_and_calculate", layer_name="values", field_name="a", expression="4")
    tool("weighted_sum", layer_name="values", fields=["a"], weights=[2], output_field="b")
    tool("linear_rescale", layer_name="values", input_field="b", start=0, end=16, output_field="c")
    tool(
        "reclassify_field",
        layer_name="values",
        input_field="c",
        rules=[{"old": 5, "value": 3}],
        output_field="d",
    )
    assert next(layer.getFeatures()).attributes() == [4, 8, 5, 3]


def test_predicates(tool, make_layer):
    make_layer("zones", "Polygon", ["POLYGON((0 0,2 0,2 2,0 2,0 0))"])
    layer = make_layer(
        "plots", "Polygon", ["POLYGON((0 0,1 0,1 1,0 1,0 0))", "POLYGON((1 1,3 1,3 3,1 3,1 1))"]
    )
    for predicate, expected in [("within", 1), ("overlaps", 2), (6, 1), (5, 2)]:
        tool("select_by_location", input_layer="plots", intersect_layer="zones", predicate=predicate)
        assert layer.selectedFeatureIds() == [expected]


def test_style_match_and_retry_undo(tool, make_layer):
    layer = make_layer("styled", wkts=[POINT, "POINT(10 20)"], fields="&field=n:integer")
    assert layer.dataProvider().changeAttributeValues({1: {0: 1}, 2: {0: 4}})
    tool("apply_graduated_style", layer_name=layer.id(), field_name="n", num_classes=2)
    name = layer.renderer().type()
    result = tool(
        "style_features_by_expression", layer_name=layer.id(), expression='"n" > 2', color="red"
    )
    assert result["matched"] == 1
    assert layer.renderer().rootRule().children()[1].isElse()
    tool(
        "style_features_by_expression",
        False,
        layer_name=layer.id(),
        expression='"nothing" > 2',
        color="red",
    )
    tool("revert_last_action")
    assert layer.renderer().type() == name
    tool("revert_last_action")
    assert layer.renderer().type() == "singleSymbol"
    tool("set_vector_layer_color", layer_name=layer.id(), color="blue")
    from qgis.PyQt.QtGui import QColor

    layer.renderer().symbol().setColor(QColor("green"))
    tool("revert_last_action", False)
    assert layer.renderer().symbol().color() == QColor("green")


def test_proximity_changes_only_after_all_inputs_valid(tool, make_layer):
    target = make_layer("styled", wkts=[POINT])
    make_layer("second", wkts=[POINT], crs=0)
    make_layer("reference", wkts=["POINT(4 35)"])
    tool(
        "highlight_features_by_proximity",
        False,
        target_layers=["styled", "second"],
        reference_layers=["reference"],
        distance=2,
    )
    assert target.renderer().type() == "singleSymbol"
    result = tool(
        "highlight_features_by_proximity",
        target_layers="styled",
        reference_layers="reference",
        distance=2,
    )
    assert result["count"] == 1
    tool("revert_last_action")
    assert target.renderer().type() == "singleSymbol"


def test_processing_retains_output_and_handles_duplicate_names(tool, make_layer):
    source = make_layer("plots", wkts=[POINT])
    output = tool(
        "run_arcgeek_tool",
        algorithm="coordinate",
        parameters={"INPUT": "plots", "OUTPUT": "memory:computed", "CALCULATE_XY": True},
    )
    computed = QgsProject.instance().mapLayer(output["layer_id"])
    assert computed.id() != source.id() and computed.getFeature(1)["X"] == 3
    make_layer("plots")
    params = {"INPUT": "plots", "DISTANCE": 5, "OUTPUT": "memory:areas"}
    tool("run_processing", False, algorithm_id="native:buffer", params=params)
    output = tool(
        "run_processing", algorithm_id="native:buffer", params=dict(params, INPUT=source.id())
    )
    assert QgsProject.instance().mapLayer(output["layer_id"]).featureCount() == 1

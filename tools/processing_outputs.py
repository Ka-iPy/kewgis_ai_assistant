"""Validate Processing outputs and retain temporary layers in the current project."""

from __future__ import annotations

import os
from qgis.core import QgsMapLayer, QgsProject, QgsVectorLayer, QgsWkbTypes

from .helpers import refresh_canvas, require_layer
from .run_context import is_cancel_requested


def _register(layer):
    if not layer.isValid():
        raise ValueError("Processing returned an invalid layer")
    if is_cancel_requested():
        raise InterruptedError("Processing cancelled")
    project = QgsProject.instance()
    if project.mapLayer(layer.id()) is None:
        if not project.addMapLayer(layer) or project.mapLayer(layer.id()) is None:
            raise ValueError("Could not register the processing output")
    return {"layer_id": layer.id(), "layer_name": layer.name(), "crs": layer.crs().authid()}


def publish_vector(iface, layer, name):
    if not isinstance(layer, QgsVectorLayer) or not layer.isValid():
        raise ValueError("Processing returned an invalid vector output")
    layer.setName(name)
    details = _register(layer)
    refresh_canvas(iface)
    return {
        "ok": True,
        **details,
        "features": layer.featureCount(),
        "geometry": QgsWkbTypes.displayString(layer.wkbType()),
    }


def resolve_inputs(algorithm, params):
    """Resolve project references without changing file paths or expression parameters."""
    resolved = dict(params)
    project = QgsProject.instance()
    names = {layer.name().strip().casefold() for layer in project.mapLayers().values()}

    def lookup(value):
        if isinstance(value, str) and (project.mapLayer(value) or value.strip().casefold() in names):
            return require_layer(value)
        return value

    for param in algorithm.parameterDefinitions():
        key = param.name()
        value = params.get(key)
        if param.type() in ("source", "vector", "raster", "layer", "maplayer") and value is not None:
            resolved[key] = lookup(value)
        elif param.type() == "multilayer" and isinstance(value, list):
            resolved[key] = [lookup(entry) for entry in value]
    return resolved


def processing_result(iface, result):
    """Retain and report actual output IDs instead of truncating object reprs."""
    if not isinstance(result, dict) or not result:
        raise ValueError("Processing returned no result")
    layers = {}
    project = QgsProject.instance()

    def convert(value):
        if isinstance(value, QgsMapLayer):
            layers[value.id()] = _register(value)
            return value.id()
        if isinstance(value, str):
            registered = project.mapLayer(value)
            if registered is not None:
                layers[value] = _register(registered)
            return value
        if isinstance(value, dict):
            return {key: convert(v) for key, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [convert(v) for v in value]
        return value if isinstance(value, (int, float, bool, type(None))) else str(value)

    for key, value in result.items():
        if key == "OUTPUT" and (value is None or isinstance(value, str) and not value):
            raise ValueError("Processing returned an empty output")
        if (
            key.startswith("OUTPUT")
            and isinstance(value, str)
            and os.path.isabs(value)
            and not value.startswith("/vsi")
            and not os.path.exists(value.split("|", 1)[0])
        ):
            raise ValueError(f"Output does not exist: {value}")
    response = {"ok": True, "result": convert(result)}
    if layers:
        response["layers"] = list(layers.values())
        if len(layers) == 1:
            response.update(next(iter(layers.values())))
    refresh_canvas(iface)
    return response

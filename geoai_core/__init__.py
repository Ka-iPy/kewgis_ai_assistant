"""GeoAI orchestration. Only this module touches the active QGIS project."""

from __future__ import annotations

import os
from qgis.core import (
    QgsMapRendererParallelJob,
    QgsMapSettings,
    QgsProcessingUtils,
    QgsProject,
    QgsRasterLayer,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QEventLoop, QTimer

from ..tools.background import run_io
from ..tools.dependency_manager import capabilities
from ..tools.helpers import require_layer
from ..tools.run_context import is_cancel_requested
from .inference import Inference
from .outputs import write_render


def export_canvas_to_raster(iface, layer):
    """Only render the requested imagery. Write the actual rendered extent and CRS."""
    if iface is None or iface.mapCanvas() is None:
        raise ValueError("The requested image needs a map canvas")
    source = iface.mapCanvas().mapSettings()
    settings = QgsMapSettings()
    settings.setLayers([layer])
    settings.setDestinationCrs(source.destinationCrs())
    settings.setTransformContext(QgsProject.instance().transformContext())
    settings.setExtent(source.visibleExtent())
    settings.setOutputSize(source.outputSize())
    if not settings.hasValidSettings() or not settings.destinationCrs().isValid():
        raise ValueError("Invalid map dimensions, extent or CRS")
    job = QgsMapRendererParallelJob(settings)
    loop = QEventLoop()
    job.finished.connect(loop.quit)
    timer = QTimer()
    timer.timeout.connect(lambda: loop.quit() if is_cancel_requested() else None)
    timer.start(50)
    timeout = QTimer()
    timeout.setSingleShot(True)
    timeout.timeout.connect(loop.quit)
    timeout.start(120000)
    job.start()
    if job.isActive():
        (getattr(loop, "exec", None) or loop.exec_)()
    timer.stop()
    timeout.stop()
    if job.isActive():
        job.cancel()
        raise RuntimeError("Image render cancelled or timed out")
    if job.errors():
        raise ValueError("Image rendering failed: " + str(job.errors()[0].message))
    image = job.renderedImage()
    path = QgsProcessingUtils.generateTempFilename("imagery.tif")
    png = path + ".png"
    if image.isNull() or not image.save(png, "PNG"):
        raise ValueError("Could not save the rendered image")
    extent = settings.visibleExtent()
    bounds = (extent.xMinimum(), extent.yMinimum(), extent.xMaximum(), extent.yMaximum())
    return run_io(write_render, png, path, bounds, settings.destinationCrs().toWkt())


def _source(iface, layer, model, options):
    if not isinstance(layer, QgsRasterLayer) or not layer.isValid():
        raise ValueError("Choose a valid raster layer")
    if model == "water_segmentation":
        order = options.get("band_order")
        if not order or layer.bandCount() < 4:
            raise ValueError("Water detection requires red, green, blue and NIR bands and a band_order")
        if isinstance(order, list):
            if (
                len(order) != 4
                or len(set(order)) != 4
                or not all(type(x) is int and 1 <= x <= layer.bandCount() for x in order)
            ):
                raise ValueError("Provide four distinct one-based band numbers")
        elif order not in ("naip", "sentinel2", "landsat"):
            raise ValueError("Unknown band order")
    if model in ("segmentation", "instance_segmentation"):
        if not os.path.isfile(options.get("model_path") or ""):
            raise ValueError("Provide the path of an existing trained model file")
        if options.get("num_channels", 3) > layer.bandCount():
            raise ValueError("Raster lacks the requested model channels")
    if model in ("samgeo", "moondream") and not str(options.get("prompt") or "").strip():
        raise ValueError("Specify the target or question in prompt")
    path = layer.source().split("|", 1)[0]
    if os.path.isfile(path):
        if not layer.crs().isValid() and model != "moondream":
            raise ValueError("A georeferenced raster is required")
        return path
    if model == "water_segmentation" or options.get("num_channels", 3) != 3:
        raise ValueError("Supply a local multispectral raster to preserve the original bands")
    return export_canvas_to_raster(iface, layer)


def _publish(output, name, result, model):
    if model == "moondream":
        if not result.get("answer"):
            raise ValueError("Missing model response")
        return {"status": "ok", "model": model, "answer": result["answer"]}
    if result.get("features") == 0:
        return {
            "status": "ok",
            "model": model,
            "features": 0,
            "no_detections": True,
            "message": "No detections. No layer was added.",
        }
    if not result.get("features") or not os.path.isfile(output):
        raise ValueError("Inference did not produce a vector file")
    layer = QgsVectorLayer(output, name, "ogr")
    if not layer.isValid() or not layer.crs().isValid() or layer.featureCount() != result["features"]:
        raise ValueError("Output geometry count or spatial reference could not be verified")
    project = QgsProject.instance()
    if is_cancel_requested():
        raise InterruptedError("Cancelled by user.")
    if not project.addMapLayer(layer) or project.mapLayer(layer.id()) is None:
        raise ValueError("Failed to register the output layer")
    return {
        "status": "ok",
        "model": model,
        "layer": name,
        "layer_name": name,
        "layer_id": layer.id(),
        "path": output,
        "crs": layer.crs().authid(),
        **result,
    }


def run_model(iface, layer_name, model, output_name=None, **options):
    available = capabilities()
    if model not in available:
        raise ValueError(f"Unsupported model {model}")
    fallback = model == "deepforest" and available[model] and not available["samgeo"]
    if fallback:
        model = "samgeo"
        options["prompt"] = "tree crowns"
    if available[model]:
        return {
            "status": "error",
            "reason": "missing_dependency",
            "model": model,
            "message": "Open Plugins → GAIA → GeoAI Setup. Missing " + ", ".join(available[model]),
        }
    layer = require_layer(layer_name)
    name = output_name or f"{layer.name()}_{model}"
    path = _source(iface, layer, model, options)
    output = QgsProcessingUtils.generateTempFilename("detections.gpkg")
    invocation = Inference()
    result = run_io(
        invocation.run, model, path, output, options, deadline=5400, on_cancel=invocation.cancel
    )
    if is_cancel_requested():
        raise InterruptedError("Cancelled by user.")
    response = _publish(output, name, result, model)
    if fallback:
        response.update(fallback_used=True, original_model="deepforest")
    return response


def geoai_clear_gpu():
    """Only release processes actually owned by the loaded Gaia panels."""
    from ..ai_dock import AI_DOCK_INSTANCE

    panels = getattr(AI_DOCK_INSTANCE, "geoai_panels", None)
    released = []
    for key, attr in (("samgeo", "sam"), ("deepforest", "deepforest"), ("moondream", "moondream")):
        panel = getattr(panels, f"_{key}_dock", None)
        client = getattr(panel, attr, None)
        if client and callable(getattr(client, "close", None)):
            run_io(client.close)
            setattr(panel, attr, None)
            released.append(key)
    return {
        "status": "ok",
        "released": released,
        "message": "Released panel models"
        if released
        else "No persistent Gaia model clients were loaded.",
    }

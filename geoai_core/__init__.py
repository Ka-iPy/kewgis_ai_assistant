"""geoai_core — Pure programmatic wrappers for GeoAI models.

NO UI. NO dialogs. NO buttons. Only input -> output.

Dependencies are auto-checked, installed, and retried.
Basemaps are automatically exported to raster before processing.
Failures return structured error dicts — never silent failures.
"""

from __future__ import annotations

import logging
import os
import tempfile
from typing import Any, Optional

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsMapLayer,
    QgsProject,
    QgsRasterLayer,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QRectF
from qgis.PyQt.QtGui import QColor, QPainter

logger = logging.getLogger("geoai_core")


def _ensure_geoai_importable():
    """Ensure the external geoai plugin is on sys.path."""
    from ..geoai_panels import ensure_geoai_plugin_importable

    ensure_geoai_plugin_importable()


def _resolve_layer(layer_name: str) -> QgsMapLayer:
    """Resolve a layer by name from the current QGIS project."""
    target = layer_name.lower().strip()
    for layer in QgsProject.instance().mapLayers().values():
        if layer.name().lower() == target:
            logger.info(f"[GeoAI] Resolved layer: {layer.name()} (type={layer.type()})")
            return layer
    raise ValueError(f"Layer not found: {layer_name!r}")


def is_valid_ml_input(layer: QgsMapLayer) -> bool:
    """Check if a layer is valid for ML input.

    Basemaps (WMS/WMTS/XYZ tiles) are NOT valid — they are compressed tiles,
    not raw raster data suitable for model inference.
    """
    if layer.type() != QgsMapLayer.RasterLayer:
        return False

    provider_name = layer.dataProvider().name() if layer.dataProvider() else ""
    invalid_providers = {"wms", "wmts", "wcs"}

    if provider_name.lower() in invalid_providers:
        return False

    source = layer.source() or ""
    if provider_name.lower() in invalid_providers:
        return False

    return True


def prepare_layer_for_ai(layer_name: str) -> dict[str, Any]:
    """Prepare a layer for AI/ML inference.

    If the layer is a valid raster, returns it directly.
    If the layer is a basemap/tiled layer, exports the canvas to raster first.
    If the layer is a vector, returns a structured error.

    This is the mandatory preprocessing step before any GeoAI operation.

    Args:
        layer_name: Name of the layer to prepare.

    Returns:
        dict with status and either layer or error details.
    """
    logger.info(f"[GeoAI] Preparing layer for AI: {layer_name}")

    layer = _resolve_layer(layer_name)

    if layer.type() == QgsMapLayer.VectorLayer:
        return {
            "status": "error",
            "reason": "vector_not_supported",
            "actionable": True,
            "message": (
                f"Layer '{layer_name}' is a vector layer. "
                "GeoAI models require raster imagery as input. "
                "Please provide a raster layer (e.g. GeoTIFF, satellite imagery)."
            ),
        }

    if is_valid_ml_input(layer):
        logger.info(f"[GeoAI] Layer '{layer_name}' is valid ML input.")
        return {
            "status": "ok",
            "layer": layer,
            "source": "direct",
        }

    # Basemap/tiled layer — export canvas to raster
    logger.info(
        f"[GeoAI] Layer '{layer_name}' is basemap/tiled. Exporting canvas to raster..."
    )

    export_result = export_canvas_to_raster()
    if export_result["status"] != "ok":
        return export_result

    exported_layer = QgsProject.instance().mapLayersByName(export_result["layer_name"])
    if not exported_layer:
        return {
            "status": "error",
            "reason": "export_layer_not_found",
            "actionable": False,
            "message": "Canvas export succeeded but layer not found in project.",
        }

    logger.info(f"[GeoAI] Canvas exported successfully: {export_result['layer_name']}")
    return {
        "status": "ok",
        "layer": exported_layer[0],
        "source": "canvas_export",
        "export_path": export_result["path"],
    }


def export_canvas_to_raster(
    extent: Optional[Any] = None,
    width: int = 2048,
    height: Optional[int] = None,
    output_path: Optional[str] = None,
) -> dict[str, Any]:
    """Export the visible map canvas to a temporary raster file."""
    import uuid

    from qgis.core import QgsMapRendererCustomPainterJob, QgsMapSettings
    from qgis.PyQt.QtGui import QImage

    from ..ai_dock import AI_DOCK_INSTANCE

    if AI_DOCK_INSTANCE is None or AI_DOCK_INSTANCE.iface is None:
        return {
            "status": "error",
            "reason": "iface_not_available",
            "actionable": False,
            "message": "Cannot export canvas: QGIS interface not available.",
        }

    iface = AI_DOCK_INSTANCE.iface
    canvas = iface.mapCanvas()

    if canvas is None:
        return {
            "status": "error",
            "reason": "canvas_not_available",
            "actionable": False,
            "message": "Cannot export canvas: map canvas not available.",
        }

    if extent is None:
        extent = canvas.extent()

    if height is None:
        height = (
            int(width * (extent.height() / extent.width()))
            if extent.width() > 0
            else width
        )

    settings = QgsMapSettings()
    settings.setExtent(extent)
    settings.setOutputSize(width, height)
    settings.setDestinationCrs(canvas.mapSettings().destinationCrs())
    settings.setLayers(canvas.layers())
    settings.setBackgroundColor(QColor(0, 0, 0, 0))

    if not settings.hasValidSettings():
        return {
            "status": "error",
            "reason": "invalid_map_settings",
            "actionable": False,
            "message": "Cannot create valid map settings for export.",
        }

    image = QImage(settings.outputSize(), QImage.Format.Format_ARGB32)
    image.fill(0)

    renderer = QgsMapRendererCustomPainterJob(settings, QPainter(image))
    renderer.renderSynchronously()

    if output_path is None:
        output_path = os.path.join(
            tempfile.gettempdir(), f"gaia_canvas_{uuid.uuid4().hex[:8]}.tif"
        )

    saved = image.save(output_path, "TIFF")
    if not saved:
        return {
            "status": "error",
            "reason": "save_failed",
            "actionable": True,
            "message": f"Failed to save canvas raster to: {output_path}",
        }

    layer_name = f"canvas_export_{uuid.uuid4().hex[:6]}"
    raster = QgsRasterLayer(output_path, layer_name)

    if not raster.isValid():
        return {
            "status": "error",
            "reason": "raster_load_failed",
            "actionable": True,
            "message": "Failed to load exported canvas as raster layer.",
        }

    QgsProject.instance().addMapLayer(raster)

    logger.info(f"[GeoAI] Canvas exported to: {output_path} ({width}x{height})")

    return {
        "status": "ok",
        "path": output_path,
        "layer_name": layer_name,
        "width": width,
        "height": height,
        "crs": raster.crs().authid(),
    }


# ── Main GeoAI entry points ────────────────────────────────────────────


def geoai_segment_layer(
    layer_name: str,
    model: str = "samgeo",
    output_name: Optional[str] = None,
    **kwargs,
) -> dict[str, Any]:
    """Run segmentation on a raster layer using GeoAI.

    Automatically prepares the layer (handles basemap export).
    Checks and installs dependencies with retry.
    """
    logger.info(f"[GeoAI] geoai_segment_layer: layer={layer_name}, model={model}")

    from ..tools.dependency_manager import ensure_geoai_dependency, run_with_retries

    # Prepare layer
    prep = prepare_layer_for_ai(layer_name)
    if prep["status"] != "ok":
        return prep

    layer = prep["layer"]
    out_name = output_name or f"{layer_name}_{model}_segmented"

    _ensure_geoai_importable()

    def _run_segment():
        if model == "samgeo":
            return _run_samgeo(layer, out_name, **kwargs)
        elif model == "segmentation":
            return _run_semantic_segmentation(layer, out_name, **kwargs)
        elif model == "instance_segmentation":
            return _run_instance_segmentation(layer, out_name, **kwargs)
        else:
            return {
                "status": "error",
                "reason": "unknown_model",
                "model": model,
                "actionable": True,
                "message": f"Unknown model: {model!r}. Available: samgeo, segmentation, instance_segmentation.",
            }

    return run_with_retries(_run_segment, {})


def geoai_detect_trees(
    layer_name: str,
    output_name: Optional[str] = None,
    **kwargs,
) -> dict[str, Any]:
    """Detect tree crowns using DeepForest model.

    Automatically prepares the layer, checks dependencies with retry,
    and falls back to SAM segmentation if DeepForest is unavailable.
    """
    logger.info(f"[GeoAI] geoai_detect_trees: layer={layer_name}")

    result = detect_trees_pipeline(layer_name, output_name=output_name, **kwargs)
    return result


def detect_trees_pipeline(
    layer_name: str,
    output_name: Optional[str] = None,
    **kwargs,
) -> dict[str, Any]:
    """Coordinated tree detection pipeline with automatic fallback.

    1. Tries DeepForest tree detection
    2. If DeepForest fails (missing dependency), falls back to SAM segmentation

    This function handles all retry, install, and fallback logic internally.
    """
    from ..tools.dependency_manager import run_with_retries

    out_name = output_name or f"{layer_name}_trees"

    # Primary: DeepForest
    logger.info("[GeoAI] Pipeline: Trying DeepForest tree detection...")

    def _run_deepforest():
        prep = prepare_layer_for_ai(layer_name)
        if prep["status"] != "ok":
            return prep
        layer = prep["layer"]
        _ensure_geoai_importable()
        return _run_deepforest_internal(layer, out_name, **kwargs)

    result = run_with_retries(_run_deepforest, {})

    if result["status"] == "ok":
        logger.info("[GeoAI] Pipeline: DeepForest succeeded.")
        return result

    reason = result.get("reason", "")
    if reason in ("missing_dependency", "environment_restricted"):
        logger.info(
            f"[GeoAI] Pipeline: DeepForest failed ({reason}). Falling back to SAM segmentation..."
        )
        fallback_name = output_name or f"{layer_name}_sam_trees"

        def _run_sam_fallback():
            prep = prepare_layer_for_ai(layer_name)
            if prep["status"] != "ok":
                return prep
            layer = prep["layer"]
            _ensure_geoai_importable()
            return _run_samgeo(layer, fallback_name, **kwargs)

        fallback_result = run_with_retries(_run_sam_fallback, {})

        if fallback_result["status"] == "ok":
            logger.info("[GeoAI] Pipeline: SAM fallback succeeded.")
            fallback_result["fallback_used"] = True
            fallback_result["original_model"] = "deepforest"
            return fallback_result

        logger.warning("[GeoAI] Pipeline: Both DeepForest and SAM failed.")
        return {
            "status": "error",
            "reason": "all_methods_failed",
            "actionable": True,
            "message": (
                f"Tree detection failed. DeepForest: {result.get('message', 'N/A')}. "
                f"SAM fallback: {fallback_result.get('message', 'N/A')}."
            ),
        }

    return result


def geoai_detect_water(
    layer_name: str,
    output_name: Optional[str] = None,
    **kwargs,
) -> dict[str, Any]:
    """Detect water bodies using OmniWaterMask."""
    logger.info(f"[GeoAI] geoai_detect_water: layer={layer_name}")

    from ..tools.dependency_manager import run_with_retries

    # Prepare layer
    prep = prepare_layer_for_ai(layer_name)
    if prep["status"] != "ok":
        return prep

    layer = prep["layer"]
    out_name = output_name or f"{layer_name}_water"

    _ensure_geoai_importable()

    def _run_water():
        return _run_water_segmentation(layer, out_name, **kwargs)

    return run_with_retries(_run_water, {})


def geoai_vlm_query(
    layer_name: str,
    prompt: str,
    **kwargs,
) -> dict[str, Any]:
    """Query an image using Moondream Vision-Language Model."""
    logger.info(f"[GeoAI] geoai_vlm_query: layer={layer_name}, prompt={prompt[:50]}...")

    from ..tools.dependency_manager import ensure_geoai_dependency, run_with_retries

    dep_check = ensure_geoai_dependency("torch")
    if dep_check["status"] != "ok":
        return {
            "status": "error",
            "reason": dep_check.get("reason", "missing_dependency"),
            "dependency": "torch",
            "actionable": True,
            "message": dep_check.get("message", "PyTorch not available for VLM."),
        }

    # Prepare layer
    prep = prepare_layer_for_ai(layer_name)
    if prep["status"] != "ok":
        return prep

    layer = prep["layer"]

    _ensure_geoai_importable()

    def _run_moondream():
        return _run_moondream_internal(layer, prompt, **kwargs)

    return run_with_retries(_run_moondream, {})


def geoai_clear_gpu() -> dict[str, Any]:
    """Clear GPU memory and release loaded AI models."""
    import gc

    logger.info("[GeoAI] geoai_clear_gpu: Clearing GPU memory...")

    cleared_items = []

    try:
        import torch
    except ImportError:
        torch = None

    _clear_geoai_model_instances(cleared_items)

    for _ in range(5):
        gc.collect()

    memory_info = ""
    if torch is not None and torch.cuda.is_available():
        try:
            torch.cuda.synchronize()
            torch.cuda.empty_cache()
            if hasattr(torch.cuda, "ipc_collect"):
                torch.cuda.ipc_collect()
            gc.collect()
            torch.cuda.empty_cache()
            torch.cuda.synchronize()
            cleared_items.append("CUDA cache")

            allocated = torch.cuda.memory_allocated() / 1024**2
            reserved = torch.cuda.memory_reserved() / 1024**2
            memory_info = f"\nGPU Memory: {allocated:.1f} MB allocated, {reserved:.1f} MB reserved"
        except Exception as e:
            memory_info = f"\nError clearing CUDA: {str(e)}"
    elif (
        torch is not None
        and hasattr(torch, "backends")
        and hasattr(torch.backends, "mps")
        and torch.backends.mps.is_available()
    ):
        try:
            if hasattr(torch, "mps") and hasattr(torch.mps, "synchronize"):
                torch.mps.synchronize()
            if hasattr(torch, "mps") and hasattr(torch.mps, "empty_cache"):
                torch.mps.empty_cache()
            gc.collect()
            if hasattr(torch, "mps") and hasattr(torch.mps, "synchronize"):
                torch.mps.synchronize()
            cleared_items.append("MPS cache")
            memory_info = "\nApple Metal (MPS) cache cleared."
        except Exception as e:
            memory_info = f"\nError clearing MPS: {str(e)}"
    elif torch is None:
        memory_info = "\nPyTorch not loaded."
    else:
        memory_info = "\nNo CUDA or MPS accelerator available."

    if cleared_items:
        message = f"Cleared: {', '.join(cleared_items)}{memory_info}"
    else:
        message = f"No active models to clear.{memory_info}"

    logger.info(f"[GeoAI] GPU memory cleared: {message}")
    return {"status": "ok", "message": message}


# ── Internal model runners ────────────────────────────────────────────


def _run_samgeo(layer: QgsMapLayer, output_name: str, **kwargs) -> dict[str, Any]:
    """Run SAM/SAM2/SAM3 segmentation."""
    logger.info(f"[GeoAI] Running SAM on layer: {layer.name()}")
    try:
        from geoai.core.sam import SamGeoProcessor

        processor = SamGeoProcessor()
        result = processor.process_layer(layer, output_name, **kwargs)
        return _format_result(result, output_name)
    except ImportError:
        return _fallback_error("SAM model runner", "samgeo", "segment-geospatial")
    except Exception as e:
        logger.error(f"[GeoAI] SAM failed: {e}")
        return {
            "status": "error",
            "reason": "runtime_error",
            "model": "samgeo",
            "actionable": True,
            "message": f"SAM segmentation failed: {str(e)}",
        }


def _run_semantic_segmentation(
    layer: QgsMapLayer, output_name: str, **kwargs
) -> dict[str, Any]:
    """Run semantic segmentation (U-Net, DeepLabV3+, etc.)."""
    logger.info(f"[GeoAI] Running semantic segmentation on layer: {layer.name()}")
    try:
        from geoai.core.segmentation import SemanticSegmentor

        segmentor = SemanticSegmentor()
        result = segmentor.process_layer(layer, output_name, **kwargs)
        return _format_result(result, output_name)
    except ImportError:
        return _fallback_error(
            "Semantic segmentation", "segmentation", "segmentation-models-pytorch"
        )
    except Exception as e:
        logger.error(f"[GeoAI] Semantic segmentation failed: {e}")
        return {
            "status": "error",
            "reason": "runtime_error",
            "model": "segmentation",
            "actionable": True,
            "message": f"Semantic segmentation failed: {str(e)}",
        }


def _run_instance_segmentation(
    layer: QgsMapLayer, output_name: str, **kwargs
) -> dict[str, Any]:
    """Run instance segmentation (Mask R-CNN)."""
    logger.info(f"[GeoAI] Running instance segmentation on layer: {layer.name()}")
    try:
        from geoai.core.instance_segmentation import InstanceSegmentor

        segmentor = InstanceSegmentor()
        result = segmentor.process_layer(layer, output_name, **kwargs)
        return _format_result(result, output_name)
    except ImportError:
        return _fallback_error(
            "Instance segmentation", "instance_segmentation", "detectron2"
        )
    except Exception as e:
        logger.error(f"[GeoAI] Instance segmentation failed: {e}")
        return {
            "status": "error",
            "reason": "runtime_error",
            "model": "instance_segmentation",
            "actionable": True,
            "message": f"Instance segmentation failed: {str(e)}",
        }


def _run_deepforest_internal(
    layer: QgsMapLayer, output_name: str, **kwargs
) -> dict[str, Any]:
    """Run tree crown detection with DeepForest."""
    logger.info(f"[GeoAI] Running DeepForest on layer: {layer.name()}")
    try:
        from geoai.core.deepforest import DeepForestDetector

        detector = DeepForestDetector()
        result = detector.process_layer(layer, output_name, **kwargs)
        return _format_result(result, output_name)
    except ImportError:
        return _fallback_error("DeepForest detector", "deepforest", "deepforest")
    except Exception as e:
        logger.error(f"[GeoAI] DeepForest failed: {e}")
        return {
            "status": "error",
            "reason": "runtime_error",
            "model": "deepforest",
            "actionable": True,
            "message": f"DeepForest tree detection failed: {str(e)}",
        }


def _run_water_segmentation(
    layer: QgsMapLayer, output_name: str, **kwargs
) -> dict[str, Any]:
    """Run water body detection with OmniWaterMask."""
    logger.info(f"[GeoAI] Running water segmentation on layer: {layer.name()}")
    try:
        from geoai.core.water import WaterSegmentor

        segmentor = WaterSegmentor()
        result = segmentor.process_layer(layer, output_name, **kwargs)
        return _format_result(result, output_name)
    except ImportError:
        return _fallback_error("Water segmentation", "water_segmentation", "torch")
    except Exception as e:
        logger.error(f"[GeoAI] Water segmentation failed: {e}")
        return {
            "status": "error",
            "reason": "runtime_error",
            "model": "water_segmentation",
            "actionable": True,
            "message": f"Water segmentation failed: {str(e)}",
        }


def _run_moondream_internal(
    layer: QgsMapLayer, prompt: str, **kwargs
) -> dict[str, Any]:
    """Run Moondream VLM query."""
    logger.info(f"[GeoAI] Running Moondream VLM query on layer: {layer.name()}")
    try:
        from geoai.core.moondream import MoondreamRunner

        runner = MoondreamRunner()
        result = runner.query_layer(layer, prompt, **kwargs)
        return {
            "status": "ok",
            "response": result.get("response", ""),
            "metadata": result,
        }
    except ImportError:
        return _fallback_error("Moondream VLM", "moondream", "moondream")
    except Exception as e:
        logger.error(f"[GeoAI] Moondream VLM failed: {e}")
        return {
            "status": "error",
            "reason": "runtime_error",
            "model": "moondream",
            "actionable": True,
            "message": f"VLM query failed: {str(e)}",
        }


def _clear_geoai_model_instances(cleared_items: list[str]) -> None:
    """Clear model instances from any loaded geoai modules."""
    try:
        from geoai.core.sam import SamGeoProcessor

        if hasattr(SamGeoProcessor, "_instance"):
            SamGeoProcessor._instance = None
            cleared_items.append("SAM model")
    except Exception:
        pass

    try:
        from geoai.core.deepforest import DeepForestDetector

        if hasattr(DeepForestDetector, "_instance"):
            DeepForestDetector._instance = None
            cleared_items.append("DeepForest model")
    except Exception:
        pass


def _format_result(result: Any, output_name: str) -> dict[str, Any]:
    """Format a model result into a standard response dict.

    Ensures the result layer is added to the QGIS project.
    """
    if isinstance(result, QgsVectorLayer):
        QgsProject.instance().addMapLayer(result)
        return {
            "status": "ok",
            "layer": result.name(),
            "type": "vector",
            "features": result.featureCount(),
            "crs": result.crs().authid(),
        }
    elif isinstance(result, QgsRasterLayer):
        QgsProject.instance().addMapLayer(result)
        return {
            "status": "ok",
            "layer": result.name(),
            "type": "raster",
            "width": result.width(),
            "height": result.height(),
            "crs": result.crs().authid(),
        }
    elif isinstance(result, dict):
        layer = result.get("layer")
        if isinstance(layer, QgsVectorLayer):
            QgsProject.instance().addMapLayer(layer)
            return {
                "status": "ok",
                "layer": layer.name(),
                "type": "vector",
                "features": layer.featureCount(),
                "crs": layer.crs().authid(),
                **{k: v for k, v in result.items() if k != "layer"},
            }
        elif isinstance(layer, QgsRasterLayer):
            QgsProject.instance().addMapLayer(layer)
            return {
                "status": "ok",
                "layer": layer.name(),
                "type": "raster",
                "width": layer.width(),
                "height": layer.height(),
                "crs": layer.crs().authid(),
                **{k: v for k, v in result.items() if k != "layer"},
            }
        return {"status": "ok", **result}
    else:
        return {"status": "ok", "message": str(result)}


def _fallback_error(
    model_name: str, model_key: str, pip_package: str
) -> dict[str, Any]:
    """Return a structured error when geoai core modules aren't available."""
    return {
        "status": "error",
        "reason": "missing_dependency",
        "model": model_key,
        "dependency": pip_package,
        "actionable": True,
        "message": f"{model_name} not available. Install with: pip install {pip_package}",
        "suggested_tool": ("geoai_segment" if model_key != "samgeo" else None),
    }

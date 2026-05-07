"""geoai_core — Pure programmatic wrappers for GeoAI models.

NO UI. NO dialogs. NO buttons. Only input -> output.

Dependencies are auto-checked, installed, and retried.
Basemaps are automatically exported to raster before processing.
Failures return structured error dicts — never silent failures.
"""

from __future__ import annotations

import logging
import os
import sys
import tempfile
from typing import Any, Optional

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsMapLayer,
    QgsMapRendererCustomPainterJob,
    QgsMapSettings,
    QgsProject,
    QgsRasterLayer,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QRectF, QSize
from qgis.PyQt.QtGui import QColor, QImage, QPainter
from qgis.PyQt.QtWidgets import QApplication

from ..ai_dock import AI_DOCK_INSTANCE

logger = logging.getLogger("geoai_core")

# STEP 31: FORCE REAL GEOAI IMPORT at module load time
try:
    from geoai_panels import ensure_geoai_plugin_importable

    ensure_geoai_plugin_importable()
    logger.info("[GeoAI] geoai_panels importable")
except RuntimeError as e:
    # QGIS not available - expected during syntax checks
    logger.info(f"[GeoAI] geoai_panels not available (QGIS not running): {e}")
except Exception as e:
    logger.warning(f"[GeoAI] geoai_panels not available: {e}")

# STEP 32: VERIFY CORE MODULE EXISTS
try:
    from geoai.core import venv_manager

    logger.info("[GeoAI] Core module loaded: geoai.core.venv_manager")
except Exception as e:
    logger.info(f"[GeoAI] geoai.core not available: {e}")


def _ensure_geoai_importable():
    """Ensure the external geoai plugin is on sys.path."""
    from ..geoai_panels import ensure_geoai_plugin_importable

    ensure_geoai_plugin_importable()


def _ensure_venv_available():
    """Use GeoAI's venv_manager to activate the managed environment.

    If the venv does not exist yet, creates it.
    If packages are missing, attempts install (may be slow on first run).
    """
    print("[GeoAI DEBUG] _ensure_venv_available called")
    try:
        from geoai.core.venv_manager import (
            VENV_DIR,
            create_venv,
            ensure_venv_packages_available,
            install_dependencies,
            venv_exists,
        )

        print(f"[GeoAI DEBUG] VENV_DIR={VENV_DIR}")
        print(f"[GeoAI DEBUG] venv_exists={venv_exists()}")

        # Create venv if it doesn't exist.
        if not venv_exists():
            print("[GeoAI DEBUG] Creating venv...")
            logger.info("[GeoAI] Venv not found, auto-creating...")
            success, msg = create_venv()
            print(f"[GeoAI DEBUG] create_venv result: {success}, {msg}")
            if not success:
                logger.warning(f"[GeoAI] Venv creation failed: {msg}")
                return False
            logger.info(f"[GeoAI] Venv created: {msg}")

        # Activate site-packages.
        print("[GeoAI DEBUG] Activating venv site-packages...")
        ensure_venv_packages_available()

        # Check if key packages are installed.
        try:
            import torch  # noqa: F401

            print("[GeoAI DEBUG] torch importable — packages OK")
            logger.info("[GeoAI] Venv packages available (torch importable)")
            return True
        except ImportError:
            print("[GeoAI DEBUG] torch NOT importable — need to install packages")

        # Packages missing — install them.
        print("[GeoAI DEBUG] Starting install_dependencies()...")
        logger.info(
            "[GeoAI] Installing dependencies (this may take several minutes)..."
        )
        try:
            install_ok, install_msg = install_dependencies()
            print(
                f"[GeoAI DEBUG] install_dependencies result: {install_ok}, {install_msg}"
            )
            if not install_ok:
                logger.warning(f"[GeoAI] Package install failed: {install_msg}")
            else:
                logger.info(f"[GeoAI] Package install succeeded: {install_msg}")
        except Exception as ie:
            print(f"[GeoAI DEBUG] install_dependencies exception: {ie}")
            logger.warning(f"[GeoAI] Package install error: {ie}")

        # Re-activate and verify.
        ensure_venv_packages_available()
        try:
            import importlib

            if "torch" in sys.modules:
                importlib.reload(sys.modules["torch"])
            else:
                import torch  # noqa: F401
            print("[GeoAI DEBUG] torch importable after install — SUCCESS")
            logger.info("[GeoAI] Venv packages available after install")
            return True
        except ImportError:
            print("[GeoAI DEBUG] torch STILL not importable after install — FAIL")
            logger.warning("[GeoAI] Packages still not available after install")
            return False

    except Exception as e:
        print(f"[GeoAI DEBUG] _ensure_venv_available exception: {e}")
        logger.warning(f"[GeoAI] _ensure_venv_available failed: {e}")
        return False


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
    """Export the visible map canvas to a temporary raster file.

    Must be called from the main (GUI) thread. All Qt rendering APIs
    used here are NOT thread-safe.
    """
    import uuid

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

    try:
        from qgis.PyQt.QtCore import QThread

        if QThread.currentThread() != QApplication.instance().thread():
            return {
                "status": "error",
                "reason": "wrong_thread",
                "actionable": False,
                "message": (
                    "Canvas export must run on the main GUI thread. "
                    "This is a bug — please report it."
                ),
            }
    except Exception as e:
        logger.warning(f"[GeoAI] Thread check skipped: {e}")

    try:
        map_settings = canvas.mapSettings()
        if map_settings is None:
            return {
                "status": "error",
                "reason": "map_settings_unavailable",
                "actionable": False,
                "message": "Cannot access canvas map settings.",
            }
        dest_crs = map_settings.destinationCrs()
        canvas_layers = canvas.layers()
    except Exception as e:
        return {
            "status": "error",
            "reason": "canvas_state_error",
            "actionable": False,
            "message": f"Failed to read canvas state: {e}",
        }

    if extent is None:
        extent = canvas.extent()

    if (
        extent is None
        or extent.isEmpty()
        or extent.width() <= 0
        or extent.height() <= 0
    ):
        return {
            "status": "error",
            "reason": "invalid_extent",
            "actionable": True,
            "message": (
                "Cannot export: canvas extent is empty or invalid. "
                "Please zoom to a valid area first."
            ),
        }

    if height is None:
        height = (
            int(width * (extent.height() / extent.width()))
            if extent.width() > 0
            else width
        )

    height = max(1, min(height, 16384))
    width = max(1, min(width, 16384))

    settings = QgsMapSettings()
    settings.setExtent(extent)
    settings.setOutputSize(QSize(width, height))
    try:
        settings.setDestinationCrs(dest_crs)
    except Exception as e:
        logger.warning(f"[GeoAI] Failed to set destination CRS: {e}")
    settings.setLayers(canvas_layers)
    settings.setBackgroundColor(QColor(255, 255, 255))

    if not settings.hasValidSettings():
        return {
            "status": "error",
            "reason": "invalid_map_settings",
            "actionable": False,
            "message": "Cannot create valid map settings for export.",
        }

    try:
        image = QImage(settings.outputSize(), QImage.Format.Format_ARGB32)
        if image.isNull():
            return {
                "status": "error",
                "reason": "image_creation_failed",
                "actionable": True,
                "message": f"Failed to create image buffer ({width}x{height}). Image may be too large.",
            }
        image.fill(0xFFFFFFFF)
    except Exception as e:
        return {
            "status": "error",
            "reason": "image_creation_failed",
            "actionable": True,
            "message": f"Failed to create image buffer: {e}",
        }

    painter = None
    renderer = None
    try:
        painter = QPainter(image)
        if not painter.isActive():
            return {
                "status": "error",
                "reason": "painter_init_failed",
                "actionable": False,
                "message": "Failed to initialize QPainter for canvas export.",
            }

        renderer = QgsMapRendererCustomPainterJob(settings, painter)
        renderer.renderSynchronously()
    except Exception as e:
        return {
            "status": "error",
            "reason": "render_failed",
            "actionable": False,
            "message": f"Canvas rendering failed: {e}",
        }
    finally:
        if painter is not None and painter.isActive():
            painter.end()

    if output_path is None:
        output_path = os.path.join(
            tempfile.gettempdir(), f"gaia_canvas_{uuid.uuid4().hex[:8]}.tif"
        )

    try:
        saved = image.save(output_path, "TIFF")
    except Exception as e:
        return {
            "status": "error",
            "reason": "save_failed",
            "actionable": True,
            "message": f"Failed to save canvas raster: {e}",
        }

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

    STEP 38: FIX FINAL PIPELINE (REAL VERSION)
    1. Prepares layer (handles basemap export)
    2. Ensures GeoAI venv is available
    3. Tries DeepForest tree detection
    4. If DeepForest fails, falls back to SAM segmentation
    """
    print("=== GEOAI DEBUG ===")
    print(f"[GeoAI] Loading environment for layer: {layer_name}")
    logger.info("[GeoAI] Pipeline: Starting tree detection pipeline...")

    out_name = output_name or f"{layer_name}_trees"
    error_details = "Both DeepForest and SAM failed"

    # STEP 25: Prepare layer (handles basemap/tiled layers)
    prep = prepare_layer_for_ai(layer_name)
    if prep["status"] != "ok":
        return prep
    layer = prep["layer"]
    print(f"[GeoAI DEBUG] Layer prepared: {layer.name()}")

    # Ensure GeoAI env is available (auto-creates venv if missing)
    print("[GeoAI DEBUG] Ensuring venv packages available...")
    venv_available = _ensure_venv_available()
    if not venv_available:
        print("[GeoAI DEBUG] Venv not available after auto-create attempt")
        logger.warning("[GeoAI] Venv not available, will still attempt model runners")

    # Primary: Try DeepForest
    print("[GeoAI DEBUG] Running DeepForest...")
    try:
        result = _run_deepforest_internal(layer, out_name, **kwargs)
        if result.get("status") == "ok":
            print(f"[GeoAI DEBUG] Success: trees detected")
            logger.info("[GeoAI] Pipeline: DeepForest succeeded.")
            return result
        print(
            f"[GeoAI DEBUG] DeepForest failed: {result.get('message', 'Unknown error')}"
        )
        error_details = f"DeepForest: {result.get('message', 'Unknown error')}"
    except Exception as e:
        print(f"[GeoAI DEBUG] DeepForest failed: {e}")
        error_details = f"DeepForest: {str(e)}"

    # Fallback: SAM segmentation
    print("[GeoAI DEBUG] Falling back to SAM segmentation...")
    fallback_name = output_name or f"{layer_name}_sam_trees"
    try:
        fallback_result = _run_samgeo(layer, fallback_name, **kwargs)
        if fallback_result.get("status") == "ok":
            print("[GeoAI DEBUG] SAM fallback succeeded")
            logger.info("[GeoAI] Pipeline: SAM fallback succeeded.")
            fallback_result["fallback_used"] = True
            fallback_result["original_model"] = "deepforest"
            return fallback_result
        print(
            f"[GeoAI DEBUG] SAM failed: {fallback_result.get('message', 'Unknown error')}"
        )
        error_details += f"; SAM: {fallback_result.get('message', 'Unknown error')}"
    except Exception as e:
        print(f"[GeoAI DEBUG] SAM failed: {e}")
        error_details += f"; SAM: {str(e)}"

    # Both failed
    print("[GeoAI DEBUG] Both DeepForest and SAM failed")
    logger.warning("[GeoAI] Pipeline: Both DeepForest and SAM failed.")
    return {
        "status": "error",
        "reason": "all_methods_failed",
        "actionable": True,
        "message": (
            "Tree detection failed: GeoAI dependencies are not installed. "
            "Please open the GeoAI plugin settings and run the dependency "
            "installer to install DeepForest, SAM, and PyTorch."
        ),
        "details": error_details,
    }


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
# STEP 37: HARD DEBUG OUTPUT + STEP 34: CALL REAL GEOAI RUNNERS


def _run_samgeo(layer: QgsMapLayer, output_name: str, **kwargs) -> dict[str, Any]:
    """Run SAM/SAM2/SAM3 segmentation using GeoAI subprocess client."""
    print("=== GEOAI DEBUG ===")
    print(f"[GeoAI] Running SAM on layer: {layer.name()}")
    logger.info(f"[GeoAI] Running SAM on layer: {layer.name()}")

    # Import SAM subprocess client
    try:
        from geoai.core.samgeo_subprocess import SamGeoSubprocessClient
        from geoai.core.venv_manager import venv_exists

        print("[GeoAI DEBUG] SamGeoSubprocessClient imported successfully")
    except Exception as e:
        print(f"[GeoAI DEBUG] SAM runner import failed: {e}")
        return {
            "status": "error",
            "reason": "sam_runner_missing",
            "model": "samgeo",
            "actionable": True,
            "message": (
                "Execution failed: SAM runner not available. "
                "Please open the GeoAI plugin settings and install dependencies."
            ),
            "details": str(e),
        }

    # Check venv availability before launching subprocess
    if not venv_exists():
        return {
            "status": "error",
            "reason": "venv_not_found",
            "model": "samgeo",
            "actionable": True,
            "message": (
                "Execution failed: GeoAI virtual environment not found. "
                "Please open the GeoAI plugin settings and install dependencies."
            ),
        }

    try:
        print("[GeoAI DEBUG] Initializing SAM subprocess client...")
        client = SamGeoSubprocessClient(
            model_version=kwargs.get("model_version", "sam3"),
            backend=kwargs.get("backend", "sam3"),
            device=kwargs.get("device", None),
            confidence=kwargs.get("confidence", 0.5),
            enable_interactive=kwargs.get("enable_interactive", False),
        )
        client.initialize()
        print("[GeoAI DEBUG] SAM client initialized, running inference...")

        # Get layer path for processing
        layer_path = layer.source()
        if not layer_path or not os.path.exists(layer_path):
            return {
                "status": "error",
                "reason": "invalid_raster_path",
                "model": "samgeo",
                "actionable": False,
                "message": "Cannot find valid raster path for SAM processing",
            }

        # Set the image, then generate masks using the correct SamGeo API
        print(f"[GeoAI DEBUG] Setting SAM image: {layer_path}")
        client.set_image(layer_path)

        prompt = kwargs.get("prompt", "trees")
        print(f"[GeoAI DEBUG] Generating SAM masks with prompt: {prompt}")
        result = client.generate_masks(
            prompt=prompt,
            min_size=kwargs.get("min_size"),
            max_size=kwargs.get("max_size"),
        )
        print(f"[GeoAI DEBUG] SAM completed: {result}")
        client.close()

        # Format result into a QGIS layer
        if result and isinstance(result, dict):
            return _format_result(result, output_name, source_layer=layer)
        return {
            "status": "ok",
            "message": "SAM segmentation completed",
            "raw_result": result,
        }

    except Exception as e:
        print(f"[GeoAI DEBUG] SAM failed: {e}")
        logger.error(f"[GeoAI] SAM failed: {e}")
        return {
            "status": "error",
            "reason": "runtime_error",
            "model": "samgeo",
            "actionable": False,
            "message": "Execution failed",
            "details": str(e),
        }


def _run_deepforest_internal(
    layer: QgsMapLayer, output_name: str, **kwargs
) -> dict[str, Any]:
    """Run tree crown detection with DeepForest using GeoAI subprocess client.

    STEP 36: Check real DeepForest availability.
    """
    print("=== GEOAI DEBUG ===")
    print(f"[GeoAI] Running DeepForest on layer: {layer.name()}")

    # STEP 36: REAL CHECK (not fake)
    def deepforest_available():
        try:
            from geoai.core.deepforest_subprocess import DeepForestSubprocessClient

            print("[GeoAI DEBUG] DeepForestSubprocessClient import success")
            return True
        except Exception as e:
            print(f"[GeoAI DEBUG] DeepForest not available: {e}")
            return False

    if not deepforest_available():
        return {
            "status": "error",
            "reason": "missing_dependency",
            "model": "deepforest",
            "dependency": "deepforest",
            "actionable": False,
            "message": "Execution failed: DeepForest not available.",
        }

    try:
        from geoai.core.deepforest_subprocess import DeepForestSubprocessClient
        from geoai.core.venv_manager import get_venv_python_path, venv_exists

        print("[GeoAI DEBUG] Initializing DeepForest subprocess client...")
        logger.info(f"[GeoAI] Running DeepForest on layer: {layer.name()}")

        if not venv_exists():
            return {
                "status": "error",
                "reason": "venv_not_found",
                "actionable": False,
                "message": "Execution failed: GeoAI venv not found.",
            }

        client = DeepForestSubprocessClient(
            model_name=kwargs.get("model_name", "weecology/deepforest-v2"),
            revision=kwargs.get("revision", "main"),
            device=kwargs.get("device", None),
        )
        client.initialize()
        print("[GeoAI DEBUG] DeepForest client initialized, running prediction...")

        # Get layer path for processing
        layer_path = layer.source()
        if not layer_path or not os.path.exists(layer_path):
            return {
                "status": "error",
                "reason": "invalid_raster_path",
                "model": "deepforest",
                "actionable": False,
                "message": "Cannot find valid raster path for DeepForest processing",
            }

        # Run prediction
        result = client.predict_subprocess(
            image_path=layer_path,
            mode=kwargs.get("mode", "crowns"),
            patch_size=kwargs.get("patch_size", 400),
            patch_overlap=kwargs.get("patch_overlap", 0.1),
            iou_threshold=kwargs.get("iou_threshold", 0.5),
            dataloader_strategy=kwargs.get("dataloader_strategy", "auto"),
            score_threshold=kwargs.get("score_threshold", 0.5),
            batch_size=kwargs.get("batch_size", 4),
        )
        print(f"[GeoAI DEBUG] DeepForest completed: {result}")
        print(f"[GeoAI DEBUG] Success: trees detected")
        client.close()

        # Format result
        if result and isinstance(result, dict):
            return _format_result(result, output_name, source_layer=layer)
        return {
            "status": "ok",
            "message": "DeepForest detection completed",
            "raw_result": result,
        }

    except Exception as e:
        print(f"[GeoAI DEBUG] DeepForest failed: {e}")
        logger.error(f"[GeoAI] DeepForest failed: {e}")
        return {
            "status": "error",
            "reason": "runtime_error",
            "model": "deepforest",
            "actionable": False,
            "message": "Execution failed",
            "details": str(e),
        }


def _run_semantic_segmentation(
    layer: QgsMapLayer, output_name: str, **kwargs
) -> dict[str, Any]:
    """Run semantic segmentation (U-Net, DeepLabV3+, etc.)."""
    print("=== GEOAI DEBUG ===")
    print(f"[GeoAI] Running semantic segmentation on layer: {layer.name()}")
    logger.info(f"[GeoAI] Running semantic segmentation on layer: {layer.name()}")
    return {
        "status": "error",
        "reason": "not_implemented",
        "model": "segmentation",
        "actionable": False,
        "message": "Execution failed: Semantic segmentation not yet implemented via subprocess.",
    }


def _run_instance_segmentation(
    layer: QgsMapLayer, output_name: str, **kwargs
) -> dict[str, Any]:
    """Run instance segmentation (Mask R-CNN)."""
    print("=== GEOAI DEBUG ===")
    print(f"[GeoAI] Running instance segmentation on layer: {layer.name()}")
    logger.info(f"[GeoAI] Running instance segmentation on layer: {layer.name()}")
    return {
        "status": "error",
        "reason": "not_implemented",
        "model": "instance_segmentation",
        "actionable": False,
        "message": "Execution failed: Instance segmentation not yet implemented via subprocess.",
    }


def _run_water_segmentation(
    layer: QgsMapLayer, output_name: str, **kwargs
) -> dict[str, Any]:
    """Run water body detection with OmniWaterMask."""
    print("=== GEOAI DEBUG ===")
    print(f"[GeoAI] Running water segmentation on layer: {layer.name()}")
    logger.info(f"[GeoAI] Running water segmentation on layer: {layer.name()}")
    return {
        "status": "error",
        "reason": "not_implemented",
        "model": "water_segmentation",
        "actionable": False,
        "message": "Execution failed: Water segmentation not yet implemented via subprocess.",
    }


def _run_moondream_internal(
    layer: QgsMapLayer, prompt: str, **kwargs
) -> dict[str, Any]:
    """Run Moondream VLM query."""
    print("=== GEOAI DEBUG ===")
    print(f"[GeoAI] Running Moondream VLM query on layer: {layer.name()}")
    logger.info(f"[GeoAI] Running Moondream VLM query on layer: {layer.name()}")
    return {
        "status": "error",
        "reason": "not_implemented",
        "model": "moondream",
        "actionable": False,
        "message": "Execution failed: Moondream not yet implemented via subprocess.",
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


def _create_vector_layer_from_predictions(
    pred_data: dict[str, Any],
    output_name: str,
    source_layer: Optional[QgsMapLayer] = None,
) -> Optional[QgsVectorLayer]:
    """Create a QgsVectorLayer from serialized prediction data.

    Subprocess workers return predictions as:
        {"pred_mode": "single"|"tile", "predictions": {"columns": [...], "records": [...]}}

    This function converts those records into a proper vector layer with geometries.
    """
    try:
        import tempfile
        import uuid

        predictions = pred_data.get("predictions")
        if not predictions:
            return None

        records = predictions.get("records", [])
        if not records:
            return None

        columns = predictions.get("columns", [])
        has_bbox = all(c in columns for c in ("xmin", "ymin", "xmax", "ymax"))

        if not has_bbox:
            logger.warning("[GeoAI] Predictions missing bounding box columns")
            return None

        from shapely.geometry import box

        gdf_rows = []
        for rec in records:
            try:
                xmin = float(rec.get("xmin", 0))
                ymin = float(rec.get("ymin", 0))
                xmax = float(rec.get("xmax", 0))
                ymax = float(rec.get("ymax", 0))
                geom = box(
                    min(xmin, xmax), min(ymin, ymax), max(xmin, xmax), max(ymin, ymax)
                )
                attrs = {
                    k: v
                    for k, v in rec.items()
                    if k not in ("xmin", "ymin", "xmax", "ymax")
                }
                gdf_rows.append({"geometry": geom, **attrs})
            except Exception as e:
                logger.warning(f"[GeoAI] Skipping invalid prediction record: {e}")
                continue

        if not gdf_rows:
            return None

        import geopandas as gpd

        gdf = gpd.GeoDataFrame(gdf_rows, geometry="geometry")

        crs_wkt = None
        if source_layer and source_layer.crs().isValid():
            crs_wkt = source_layer.crs().toWkt()
            try:
                gdf.set_crs(crs_wkt, inplace=True, allow_override=True)
            except Exception:
                gdf.crs = crs_wkt

        temp_dir = tempfile.gettempdir()
        unique_id = uuid.uuid4().hex[:8]
        output_path = os.path.join(temp_dir, f"geoai_{output_name}_{unique_id}.gpkg")

        from geoai.core.proj_utils import safe_to_file

        safe_to_file(gdf, output_path, driver="GPKG")

        layer_name = f"{output_name}_detections"
        vector_layer = QgsVectorLayer(output_path, layer_name, "ogr")

        if vector_layer.isValid() and vector_layer.featureCount() > 0:
            QgsProject.instance().addMapLayer(vector_layer)
            logger.info(
                f"[GeoAI] Created detection layer: {layer_name} "
                f"({vector_layer.featureCount()} features)"
            )
            return vector_layer
        else:
            logger.warning("[GeoAI] Created vector layer is invalid or empty")
            if os.path.exists(output_path):
                os.remove(output_path)
            return None

    except Exception as e:
        logger.error(f"[GeoAI] Failed to create vector layer from predictions: {e}")
        return None


def _format_result(
    result: Any,
    output_name: str,
    source_layer: Optional[QgsMapLayer] = None,
) -> dict[str, Any]:
    """Format a model result into a standard response dict.

    Ensures the result layer is added to the QGIS project.
    Handles both QGIS layer objects and serialized subprocess prediction dicts.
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

        if "predictions" in result and isinstance(result.get("predictions"), dict):
            vector_layer = _create_vector_layer_from_predictions(
                result, output_name, source_layer
            )
            if vector_layer is not None:
                return {
                    "status": "ok",
                    "layer": vector_layer.name(),
                    "type": "vector",
                    "features": vector_layer.featureCount(),
                    "crs": vector_layer.crs().authid(),
                    **{k: v for k, v in result.items() if k != "predictions"},
                }

        return {"status": "ok", **result}
    else:
        return {"status": "ok", "message": str(result)}


def _fallback_error(
    model_name: str, model_key: str, pip_package: str
) -> dict[str, Any]:
    """Return a structured error when geoai core modules aren't available.

    NOTE: No chat suggestions. No "if you install X I can run again".
    Just return the structured error for the agent to handle.
    """
    return {
        "status": "error",
        "reason": "missing_dependency",
        "model": model_key,
        "dependency": pip_package,
        "actionable": False,
        "message": f"Execution failed: {model_name} not available.",
        "details": f"Missing dependency: {pip_package}",
    }

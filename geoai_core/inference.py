"""Model subprocesses accept file paths and primitive values, never QGIS layers."""

from __future__ import annotations

import os
import threading

from ..geoai.qgis_plugin.geoai.core.deepforest_subprocess import DeepForestSubprocessClient
from ..geoai.qgis_plugin.geoai.core.geoai_task_subprocess import run_geoai_task
from ..geoai.qgis_plugin.geoai.core.moondream_subprocess import MoondreamSubprocessClient
from ..geoai.qgis_plugin.geoai.core.samgeo_subprocess import SamGeoSubprocessClient
from .outputs import boxes_to_vector, mask_to_vector


class Inference:
    """Associate cancellation with this invocation's child, including startup."""

    def __init__(self):
        self.cancelled = threading.Event()
        self.client = None
        self.process = None

    def cancel(self):
        self.cancelled.set()
        process = self.process or getattr(self.client, "process", None)
        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass

    def _started(self, process):
        self.process = process
        if self.cancelled.is_set():
            self.cancel()

    def _check(self):
        if self.cancelled.is_set():
            raise InterruptedError("Cancelled by user.")

    def run(self, model, path, output, options):
        self._check()
        mask = os.path.splitext(output)[0] + ".tif"
        if model == "deepforest":
            self.client = DeepForestSubprocessClient(
                model_name="weecology/deepforest-tree", revision="main", device=None
            )
        elif model == "samgeo":
            self.client = SamGeoSubprocessClient(
                model_version="SamGeo3",
                backend=options.get("backend", "transformers"),
                device=None,
                confidence=0.5,
                enable_interactive=False,
            )
        elif model == "moondream":
            self.client = MoondreamSubprocessClient(model_name="vikhyatk/moondream2")
        else:
            return self._task(model, path, output, mask, options)

        try:
            self.client.on_started = self._started
            self.client.initialize()
            self._check()
            if model == "moondream":
                response = self.client.query(question=options["prompt"], source=path)
                text = response.get("answer") if isinstance(response, dict) else response
                if not isinstance(text, str) or not text.strip():
                    raise ValueError("Moondream returned no answer")
                return {"answer": text.strip()}
            if model == "deepforest":
                prediction = self.client.predict_subprocess(
                    image_path=path,
                    mode="Tile",
                    patch_size=400,
                    patch_overlap=0.1,
                    iou_threshold=0.5,
                    dataloader_strategy="auto",
                    score_threshold=options.get("score_threshold", 0.5),
                    batch_size=4,
                )
                self._check()
                return {"features": boxes_to_vector(path, prediction, output)}
            self.client.set_image(path)
            self._check()
            result = self.client.generate_masks(prompt=options["prompt"])
            if result.get("mask_count") == 0:
                return {"features": 0}
            if not result.get("mask_count"):
                raise ValueError("SAM did not return a mask count")
            self._check()
            self.client.save_masks(mask, unique=True)
        finally:
            self.client.close()
        self._check()
        return {"features": mask_to_vector(path, mask, output), "mask": mask}

    def _task(self, model, path, output, mask, options):
        if model == "water_segmentation":
            action = "segment_water"
            params = {
                "input_path": path,
                "band_order": options["band_order"],
                "output_raster": mask,
                "overwrite": False,
            }
            key = "output_raster"
        elif model in ("segmentation", "instance_segmentation"):
            action = "semantic_segmentation" if model == "segmentation" else model
            params = {
                "input_path": path,
                "output_path": mask,
                "model_path": options["model_path"],
                "num_channels": options.get("num_channels", 3),
                "num_classes": options.get("num_classes", 2),
                "window_size": 512,
                "overlap": 256,
                "batch_size": 4,
            }
            if model == "segmentation":
                params["architecture"] = options.get("architecture", "unet")
                params["encoder_name"] = options.get("encoder_name", "resnet34")
            else:
                params["confidence_threshold"] = options.get("confidence_threshold", 0.5)
            key = "output_path"
        else:
            raise ValueError(f"Unknown model {model}")
        result = run_geoai_task(action, params, on_started=self._started)
        self._check()
        if not result.get(key) or os.path.abspath(result[key]) != os.path.abspath(mask):
            raise ValueError("Model did not return the requested output")
        return {"features": mask_to_vector(path, mask, output), "mask": mask}

"""Probe GeoAI packages using exactly the Python that will run the model."""

from __future__ import annotations

import json
import os
import subprocess

from ..geoai.qgis_plugin.geoai.core import venv_manager
from .background import run_io

REQUIREMENTS = {
    "samgeo": ("torch", "samgeo", "transformers"),
    "deepforest": ("torch", "deepforest"),
    "moondream": ("torch", "geoai", "transformers"),
    "segmentation": ("torch", "geoai"),
    "instance_segmentation": ("torch", "geoai"),
    "water_segmentation": ("geoai", "omniwatermask"),
}


def _get_venv_python():
    return venv_manager.get_venv_python_path()


def _probe(python, names):
    script = (
        "import importlib.util,json,sys;"
        "print(json.dumps([name for name in sys.argv[1:] if importlib.util.find_spec(name)]))"
    )
    output = subprocess.run(
        [python, "-I", "-c", script, *names],
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
        env=venv_manager._get_clean_env_for_venv(),
        **venv_manager._get_subprocess_kwargs(),
    )
    return set(json.loads(output.stdout))


def capabilities():
    python = _get_venv_python()
    installed = set()
    if os.path.isfile(python):
        names = sorted({name for required in REQUIREMENTS.values() for name in required})
        installed = run_io(_probe, python, names)
    return {key: sorted(set(names) - installed) for key, names in REQUIREMENTS.items()}

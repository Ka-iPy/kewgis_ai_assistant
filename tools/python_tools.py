"""Optional package installation explicitly scoped to the managed GeoAI environment."""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading

from . import dependency_manager
from .background import run_io
from .registry import registry


def _install(python, packages, cancelled):
    manager = dependency_manager.venv_manager
    settings = dict(
        text=True, env=manager._get_clean_env_for_venv(), **manager._get_subprocess_kwargs()
    )
    command = [
        python,
        "-I",
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--no-input",
        *packages,
    ]
    if cancelled.is_set():
        raise InterruptedError("Installation cancelled")
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **settings) as proc:
        while True:
            try:
                _, errors = proc.communicate(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                if cancelled.is_set():
                    proc.kill()
                    proc.communicate()
                    raise InterruptedError("Installation cancelled. Check GeoAI Setup before retrying.")
        if proc.returncode:
            return {
                "ok": False,
                "error": "GeoAI package installation failed",
                "details": errors[-2000:],
            }
    names = [package.split("==")[0] for package in packages]
    probe = "import importlib.metadata as m, json, sys; print(json.dumps({p:m.version(p) for p in sys.argv[1:]}))"
    check = subprocess.run(
        [python, "-I", "-c", probe, *names], capture_output=True, check=True, timeout=15, **settings
    )
    return {"ok": True, "interpreter": python, "installed": json.loads(check.stdout)}


@registry.register(
    name="qgis_install_python_dependency",
    description=(
        "Install explicitly requested packages in the existing GeoAI environment only. "
        "Use Plugins → GAIA → GeoAI Setup for initial model setup. "
        "This cannot add dependencies to QGIS scripts or ArcGeek."
    ),
    parameters={
        "type": "object",
        "properties": {
            "packages": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "description": "Package names, optionally pinned with ==version.",
            },
            "use_venv": {
                "type": "boolean",
                "default": True,
                "description": "Only the managed GeoAI environment is supported.",
            },
        },
        "required": ["packages"],
    },
)
def _tool_install_dependency(iface, args):
    packages = args.get("packages")
    if args.get("use_venv", True) is not True:
        raise ValueError("Only the GeoAI environment can be modified. QGIS Python is unchanged.")
    if (
        not isinstance(packages, list)
        or not packages
        or not all(
            isinstance(p, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*(?:==[A-Za-z0-9.+_-]+)?", p)
            for p in packages
        )
    ):
        raise ValueError("Specify package names or exact versions such as numpy==2.2.6")
    python = dependency_manager._get_venv_python()
    if not os.path.isfile(python):
        raise ValueError("Open Plugins → GAIA → GeoAI Setup to create the GeoAI environment first.")
    cancelled = threading.Event()
    return run_io(_install, python, packages, cancelled, deadline=300, on_cancel=cancelled.set)

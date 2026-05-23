"""AI tool to install Python dependencies into the QGIS environment."""

from __future__ import annotations

import subprocess
import sys
import os
from typing import Any

from .registry import registry

@registry.register(
    name="qgis_install_python_dependency",
    description=(
        "Install one or more Python packages using pip. "
        "This tool attempts to install packages into the current QGIS Python environment. "
        "Use this when you encounter an ImportError or when a specific library is needed for a script."
    ),
    parameters={
        "type": "object",
        "properties": {
            "packages": {
                "type": "array",
                "items": {"type": "string"},
                "description": "List of pip package names to install (e.g., ['pandas', 'scipy']).",
            },
            "use_venv": {
                "type": "boolean",
                "description": "If true, attempts to install into the GeoAI venv (~/.qgis_geoai) if it exists.",
                "default": False,
            },
        },
        "required": ["packages"],
    },
)
def _tool_install_dependency(iface, args: dict[str, Any]) -> dict[str, Any]:
    packages = args.get("packages", [])
    if not packages:
        raise ValueError("No packages specified for installation.")

    use_venv = args.get("use_venv", False)
    
    # Determine which python/pip to use
    pip_cmd = [sys.executable, "-m", "pip", "install"]
    
    if use_venv:
        from .dependency_manager import _get_venv_pip
        venv_pip = _get_venv_pip()
        if os.path.isfile(venv_pip):
            pip_cmd = [venv_pip, "install"]
        else:
            return {
                "ok": False, 
                "error": "GeoAI venv pip not found. Try installing without use_venv=True first."
            }

    # Add packages to command
    pip_cmd.extend(packages)
    
    try:
        # Run pip install
        process = subprocess.run(
            pip_cmd,
            capture_output=True,
            text=True,
            timeout=300,
        )
        
        if process.returncode == 0:
            return {
                "ok": True,
                "message": f"Successfully installed: {', '.join(packages)}",
                "output": process.stdout
            }
        else:
            return {
                "ok": False,
                "error": f"Installation failed with return code {process.returncode}",
                "details": process.stderr
            }
            
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "Installation timed out after 5 minutes."}
    except Exception as e:
        return {"ok": False, "error": f"An unexpected error occurred: {str(e)}"}

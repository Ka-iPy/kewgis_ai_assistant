"""dependency_manager — Auto-detect, install, and retry GeoAI dependencies.

Uses the GeoAI venv at ~/.qgis_geoai/ for reliable dependency management.
NO UI. NO excuses. Always try to fix the environment or return structured failure.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from typing import Any, Callable

logger = logging.getLogger("geoai_deps")

_GEOAI_DEPS = {
    "deepforest": {"import_name": "deepforest", "pip_name": "deepforest"},
    "samgeo": {"import_name": "samgeo", "pip_name": "segment-geospatial"},
    "torch": {"import_name": "torch", "pip_name": "torch"},
    "timm": {"import_name": "timm", "pip_name": "timm"},
    "segment_anything": {
        "import_name": "segment_anything",
        "pip_name": "segment-anything",
    },
    "rasterio": {"import_name": "rasterio", "pip_name": "rasterio"},
    "pystac_client": {"import_name": "pystac_client", "pip_name": "pystac-client"},
    "planetary_computer": {"import_name": "planetary_computer", "pip_name": "planetary-computer"},
}

_GEOAI_VENV_PATH = os.path.expanduser("~/.qgis_geoai")


def _find_venv_dir() -> str:
    """Find the versioned venv directory inside ~/.qgis_geoai/.

    The venv_manager creates ``venv_pyX.Y/`` directories. Try the
    canonical import first, then fall back to scanning on disk.
    """
    try:
        from geoai.core.venv_manager import VENV_DIR

        if os.path.isdir(VENV_DIR):
            return VENV_DIR
    except Exception:
        pass

    # Fallback: scan for venv_py* directories
    if os.path.isdir(_GEOAI_VENV_PATH):
        for entry in sorted(os.listdir(_GEOAI_VENV_PATH), reverse=True):
            if entry.startswith("venv_py") and os.path.isdir(
                os.path.join(_GEOAI_VENV_PATH, entry)
            ):
                return os.path.join(_GEOAI_VENV_PATH, entry)

    # Last resort: use Python version from the current interpreter
    py_ver = f"py{sys.version_info.major}.{sys.version_info.minor}"
    return os.path.join(_GEOAI_VENV_PATH, f"venv_{py_ver}")


def _get_venv_python() -> str:
    """Get path to the venv Python executable."""
    venv_dir = _find_venv_dir()
    if sys.platform == "win32":
        return os.path.join(venv_dir, "Scripts", "python.exe")
    return os.path.join(venv_dir, "bin", "python3")


def _get_venv_pip() -> str:
    """Get path to the venv pip executable."""
    venv_dir = _find_venv_dir()
    if sys.platform == "win32":
        return os.path.join(venv_dir, "Scripts", "pip.exe")
    return os.path.join(venv_dir, "bin", "pip")


def ensure_geoai_dependency(name: str, auto_install: bool = True) -> dict[str, Any]:
    """Ensure a GeoAI dependency is available.

    Tries to import the module. If missing:
    1. Attempts GeoAI venv activation/install
    2. Falls back to pip install in current environment
    3. Returns structured failure if all methods fail

    Args:
        name: Dependency key (e.g. "deepforest", "samgeo", "torch").
        auto_install: Whether to attempt automatic installation.

    Returns:
        dict with status, and optionally reason/actionable info.
    """
    dep = _GEOAI_DEPS.get(name)
    if dep is None:
        return {
            "status": "error",
            "reason": "unknown_dependency",
            "dependency": name,
            "actionable": False,
            "message": f"Unknown dependency: {name}",
        }

    import_name = dep["import_name"]

    if _try_import(import_name):
        return {"status": "ok", "dependency": name}

    if not auto_install:
        return {
            "status": "error",
            "reason": "missing_dependency",
            "dependency": name,
            "pip_package": dep["pip_name"],
            "actionable": True,
            "message": f"GeoAI dependency '{name}' is not installed.",
        }

    install_result = _install_dependency(name, dep)
    if install_result["status"] == "ok":
        return install_result

    return install_result


def run_with_retries(
    tool_fn: Callable, args: dict, max_retries: int = 2
) -> dict[str, Any]:
    """Run a tool function with automatic retry on dependency errors.

    If the tool fails due to missing_dependency, attempts to install
    the dependency and retries.

    Args:
        tool_fn: The tool function to call.
        args: Arguments to pass to the tool function.
        max_retries: Maximum number of retry attempts.

    Returns:
        Result dict from the tool function.
    """
    result = None

    for attempt in range(max_retries):
        if attempt > 0:
            logger.info(f"[GeoAI] Retry attempt {attempt}/{max_retries}")

        result = tool_fn(**args)

        if result.get("status") != "error":
            return result

        reason = result.get("reason", "")
        if reason == "missing_dependency":
            dep_name = result.get("dependency")
            if dep_name:
                logger.info(f"[GeoAI] Installing missing dependency: {dep_name}")
                install_result = _install_dependency_by_name(dep_name)
                if install_result["status"] == "ok":
                    logger.info(f"[GeoAI] Dependency installed, retrying tool...")
                    continue

        return result

    return result


def _install_dependency(name: str, dep: dict) -> dict[str, Any]:
    """Install a dependency using GeoAI venv_manager first (correct path for this setup)."""
    pip_name = dep["pip_name"]
    import_name = dep["import_name"]

    # Option A: GeoAI venv_manager (PREFERRED - this is the correct path for the setup)
    logger.info(f"[GeoAI] Attempting install via GeoAI venv_manager for {pip_name}")
    result = _install_via_geoai_venv_manager(name, pip_name, import_name)
    if result["status"] == "ok":
        return result
    logger.info(f"[GeoAI] GeoAI venv_manager failed: {result.get('message', '')}")

    # Option B: GeoAI venv pip (fallback)
    if os.path.isfile(_get_venv_pip()):
        logger.info(f"[GeoAI] Falling back to GeoAI venv pip at {_GEOAI_VENV_PATH}")
        result = _install_via_venv(pip_name, import_name)
        if result["status"] == "ok":
            return result
        logger.warning(
            f"[GeoAI] GeoAI venv pip install failed: {result.get('message', '')}"
        )

    # Option C: pip in current environment (last resort for Flatpak)
    logger.info(f"[GeoAI] Falling back to system pip for {pip_name}")
    result = _install_via_system_pip(pip_name, import_name)
    if result["status"] == "ok":
        return result

    return {
        "status": "error",
        "reason": "environment_restricted",
        "dependency": name,
        "pip_package": pip_name,
        "actionable": False,
        "message": (
            f"Cannot install '{pip_name}' in this QGIS environment. "
            f"The GeoAI venv at ~/.qgis_geoai/ should handle this. "
            f"If issues persist, use the GeoAI plugin's dependency installer."
        ),
    }


def _install_dependency_by_name(name: str) -> dict[str, Any]:
    """Install a dependency by its short name (e.g. 'deepforest')."""
    dep = _GEOAI_DEPS.get(name)
    if dep is None:
        return {
            "status": "error",
            "reason": "unknown_dependency",
            "dependency": name,
            "actionable": False,
        }
    return _install_dependency(name, dep)


def _try_import(import_name: str) -> bool:
    """Try to import a module without polluting sys.modules on failure."""
    try:
        __import__(import_name)
        return True
    except ImportError:
        return False
    except Exception:
        return False


def _install_via_venv(pip_name: str, import_name: str) -> dict[str, Any]:
    """Install via the GeoAI virtual environment."""
    try:
        result = subprocess.run(
            [_get_venv_pip(), "install", "--quiet", pip_name],
            capture_output=True,
            text=True,
            timeout=300,
        )

        if result.returncode != 0:
            return {
                "status": "error",
                "reason": "venv_install_failed",
                "dependency": pip_name,
                "actionable": True,
                "message": f"GeoAI venv pip install failed: {result.stderr[:300]}",
            }

        if _try_import(import_name):
            return {
                "status": "ok",
                "dependency": pip_name,
                "message": f"Installed {pip_name} via GeoAI venv.",
            }

        return {
            "status": "error",
            "reason": "venv_import_failed",
            "dependency": pip_name,
            "actionable": True,
            "message": f"pip install succeeded in venv but import of {import_name} failed.",
        }

    except Exception as e:
        return {
            "status": "error",
            "reason": "venv_install_exception",
            "dependency": pip_name,
            "actionable": True,
            "message": f"GeoAI venv install error: {str(e)}",
        }


def _install_via_system_pip(pip_name: str, import_name: str) -> dict[str, Any]:
    """Install via system pip in current QGIS Python environment."""
    try:
        # 1. Try standard install first
        logger.info(f"[GeoAI] Attempting standard pip install for {pip_name}")
        result = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--quiet", pip_name],
            capture_output=True,
            text=True,
            timeout=300,
        )

        if result.returncode == 0 and _try_import(import_name):
            return {
                "status": "ok",
                "dependency": pip_name,
                "message": f"Installed {pip_name} via system pip.",
            }

        # 2. Try --user install as a fallback for restricted environments (Flatpak)
        logger.info(f"[GeoAI] Attempting --user install for {pip_name}")
        result = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--user", "--quiet", pip_name],
            capture_output=True,
            text=True,
            timeout=300,
        )

        if result.returncode == 0:
            if _try_import(import_name):
                return {
                    "status": "ok",
                    "dependency": pip_name,
                    "message": f"Installed {pip_name} via system pip (--user).",
                }
            else:
                return {
                    "status": "error",
                    "reason": "pip_import_failed",
                    "dependency": pip_name,
                    "actionable": True,
                    "message": f"pip install succeeded but import of {import_name} failed. You may need to restart QGIS.",
                }

        return {
            "status": "error",
            "reason": "pip_install_failed",
            "dependency": pip_name,
            "actionable": True,
            "message": f"pip install failed (return code {result.returncode}): {result.stderr[:300]}",
        }

    except FileNotFoundError:
        return {
            "status": "error",
            "reason": "pip_not_found",
            "dependency": pip_name,
            "actionable": True,
            "message": "pip is not available in this environment.",
        }
    except subprocess.TimeoutExpired:
        return {
            "status": "error",
            "reason": "install_timeout",
            "dependency": pip_name,
            "actionable": True,
            "message": f"Installation of {pip_name} timed out (>5 min).",
        }
    except Exception as e:
        return {
            "status": "error",
            "reason": "pip_install_exception",
            "dependency": pip_name,
            "actionable": True,
            "message": f"pip install error: {str(e)}",
        }


def _install_via_geoai_venv_manager(
    name: str, pip_name: str, import_name: str
) -> dict[str, Any]:
    """Install via the GeoAI plugin's venv_manager module.

    If the venv doesn't exist yet, creates it and installs dependencies first.
    """
    try:
        from ..geoai_panels import ensure_geoai_plugin_importable

        ensure_geoai_plugin_importable()

        from geoai.core.venv_manager import (
            create_venv,
            ensure_venv_packages_available,
            install_dependencies,
            venv_exists,
        )

        # Auto-create venv if it doesn't exist yet.
        if not venv_exists():
            logger.info("[GeoAI] Venv not found, auto-creating...")
            success, msg = create_venv()
            if not success:
                logger.warning(f"[GeoAI] Venv creation failed: {msg}")
                return {
                    "status": "error",
                    "reason": "venv_creation_failed",
                    "dependency": pip_name,
                    "actionable": True,
                    "message": f"GeoAI venv creation failed: {msg}",
                }
            logger.info(f"[GeoAI] Venv created: {msg}")

            # Install core packages into the new venv.
            logger.info("[GeoAI] Installing dependencies into new venv...")
            install_ok, install_msg = install_dependencies()
            if not install_ok:
                logger.warning(f"[GeoAI] Dependency install failed: {install_msg}")

        logger.info(f"[GeoAI] Using GeoAI venv_manager for {pip_name}")
        ensure_venv_packages_available()

        if _try_import(import_name):
            return {
                "status": "ok",
                "dependency": pip_name,
                "message": f"Installed {pip_name} via GeoAI venv_manager.",
            }

    except ImportError:
        pass
    except Exception as e:
        logger.warning(f"[GeoAI] GeoAI venv_manager failed: {e}")

    return {
        "status": "error",
        "reason": "venv_manager_failed",
        "dependency": pip_name,
        "actionable": True,
        "message": f"GeoAI venv_manager could not install {pip_name}.",
    }

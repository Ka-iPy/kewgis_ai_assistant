"""geoai_panels — Bridge package for GeoAI QGIS plugin dock widgets.

Adds the GeoAI QGIS plugin source directory to ``sys.path`` so that
its dialogs, workers, and core modules can be imported transparently
(e.g. ``from geoai.dialogs.moondream import MoondreamDockWidget``).

Dependency management is delegated to the GeoAI venv manager, which
installs PyTorch and other heavy packages into ``~/.qgis_geoai/``.
"""

from __future__ import annotations

import os
import sys

# Path to the GeoAI QGIS plugin package (geoai/qgis_plugin/geoai/).
_PLUGIN_SRC = os.path.join(
    os.path.dirname(os.path.dirname(__file__)),  # kewgis_ai_assistant/
    "geoai", "qgis_plugin",
)

# Convenience reference to the geoai plugin package directory itself.
GEOAI_PLUGIN_DIR = os.path.join(_PLUGIN_SRC, "geoai")


def ensure_geoai_plugin_importable():
    """Ensure ``geoai/qgis_plugin/`` is on ``sys.path`` so dialog imports work.

    Idempotent — safe to call multiple times.
    """
    if _PLUGIN_SRC not in sys.path:
        sys.path.insert(0, _PLUGIN_SRC)


def ensure_dependencies(iface, action_name: str) -> bool:
    """Check if GeoAI dependencies are installed; show installer if not.

    Args:
        iface: QGIS interface instance.
        action_name: Name of the pending dock to open after install
            (e.g. ``"moondream"``, ``"samgeo"``).

    Returns:
        ``True`` if dependencies are available, ``False`` if installer was shown.
    """
    ensure_geoai_plugin_importable()

    try:
        from geoai.core.venv_manager import (
            ensure_venv_packages_available,
            get_venv_status,
        )

        is_ready, _msg = get_venv_status()
        if is_ready:
            ensure_venv_packages_available()
            return True
    except Exception:
        pass

    return False


def get_icon_path(filename: str) -> str:
    """Return the absolute path to a GeoAI icon bundled with KewGIS.

    Args:
        filename: Icon file name (e.g. ``"deepforest.svg"``).

    Returns:
        Absolute path to the icon file (may not exist if not bundled).
    """
    kewgis_dir = os.path.dirname(os.path.dirname(__file__))
    return os.path.join(kewgis_dir, "icons", "geoai", filename)

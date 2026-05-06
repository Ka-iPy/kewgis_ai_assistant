"""geoai_panels — Bridge package for GeoAI QGIS plugin core modules.

Adds the GeoAI QGIS plugin source directory to ``sys.path`` so that
its core modules can be imported transparently
(e.g. ``from geoai.core.sam import SamGeoProcessor``).

Dependency management is delegated to the GeoAI venv manager, which
installs PyTorch and other heavy packages into ``~/.qgis_geoai/``.

NOTE: This module does NOT import or expose any UI components.
All GeoAI functionality used by the AI assistant is programmatic only.
"""

from __future__ import annotations

import os
import sys

# Path to the GeoAI QGIS plugin package (geoai/qgis_plugin/geoai/).
_PLUGIN_SRC = os.path.join(
    os.path.dirname(os.path.dirname(__file__)),  # gaia_alpha/
    "geoai",
    "qgis_plugin",
)

# Convenience reference to the geoai plugin package directory itself.
GEOAI_PLUGIN_DIR = os.path.join(_PLUGIN_SRC, "geoai")


def ensure_geoai_plugin_importable():
    """Ensure ``geoai/qgis_plugin/`` is on ``sys.path`` so core module imports work.

    Idempotent — safe to call multiple times.
    """
    if _PLUGIN_SRC not in sys.path:
        sys.path.insert(0, _PLUGIN_SRC)

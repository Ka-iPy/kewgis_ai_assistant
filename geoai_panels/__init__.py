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


def _find_geoai_plugin_path():
    """Find the GeoAI QGIS plugin path that contains geoai/core/."""
    # Method 1: Check next to this file (development mode)
    base = os.path.dirname(os.path.dirname(__file__))
    candidate = os.path.join(base, "geoai", "qgis_plugin")
    if os.path.exists(os.path.join(candidate, "geoai", "core")):
        return candidate

    # Method 2: Check inside the plugin directory (installed mode)
    # __file__ might be: .../plugins/kewgis_ai_assistant/geoai_panels/__init__.py
    # We want: .../plugins/kewgis_ai_assistant/geoai/qgis_plugin
    candidate2 = os.path.join(base, "geoai", "qgis_plugin")
    if os.path.exists(candidate2):
        return candidate2

    # Method 3: Check if geoai/qgis_plugin is a sibling of this package
    candidate3 = os.path.join(base, "..", "geoai", "qgis_plugin")
    candidate3 = os.path.normpath(candidate3)
    if os.path.exists(candidate3):
        return candidate3

    return None


# Path to the GeoAI QGIS plugin package (geoai/qgis_plugin/).
_PLUGIN_SRC = _find_geoai_plugin_path()

# Convenience reference to the geoai plugin package directory itself.
if _PLUGIN_SRC:
    GEOAI_PLUGIN_DIR = os.path.join(_PLUGIN_SRC, "geoai")
else:
    GEOAI_PLUGIN_DIR = None


def _qgis_available():
    """Check if QGIS is available (i.e., we're running inside QGIS)."""
    try:
        import qgis

        return True
    except ImportError:
        return False


def ensure_geoai_plugin_importable():
    """Ensure ``geoai/qgis_plugin/`` is on ``sys.path`` so core module imports work.

    Idempotent — safe to call multiple times.

    Only adds the path if QGIS is available, to prevent import errors
    when running outside QGIS (e.g., during syntax checks).
    """
    if not _PLUGIN_SRC:
        raise RuntimeError(
            "GeoAI plugin path not found. "
            "Expected geoai/qgis_plugin/ next to geoai_panels/"
        )

    # Only add path and allow geoai imports when inside QGIS
    if not _qgis_available():
        raise RuntimeError(
            "QGIS is not available. GeoAI plugin imports only work inside QGIS."
        )

    if _PLUGIN_SRC not in sys.path:
        sys.path.insert(0, _PLUGIN_SRC)

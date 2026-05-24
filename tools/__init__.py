"""tools — AI tool definitions and QGIS-side execution.

Importing this package registers every tool with the shared ``registry``
singleton and exposes the same public API that was previously in ``qgis_tools.py``.
"""

from __future__ import annotations

from typing import Any

# 1) Import the shared registry (creates the singleton)
from .registry import registry  # noqa: F401

# 2) Side-effect imports — each module registers its tools with `registry`
from . import layer_tools   # noqa: F401
from . import analysis_tools  # noqa: F401
from . import style_tools  # noqa: F401
from . import advanced_tools  # noqa: F401
from . import processing_tools  # noqa: F401
from . import arcgeek_tools  # noqa: F401
from . import geoai_tools  # noqa: F401
from . import geo_api_tools  # noqa: F401
from . import osm_tools  # noqa: F401
from . import suitability_tools  # noqa: F401
from . import introspection_tools  # noqa: F401
from . import scripting_tools  # noqa: F401
from . import python_tools  # noqa: F401
from . import ui_tools      # noqa: F401
from . import ui_automation_tools # noqa: F401

# 3) Public API (backwards-compatible with old qgis_tools.py consumers)
TOOLS = registry.tools

_SIMPLE_MODE_EXCLUDED = {"qgis_execute_python_code", "qgis_plan_and_execute", "qgis_run_script"}
SIMPLE_MODE_TOOLS = [
    t for t in registry.tools if t["function"]["name"] not in _SIMPLE_MODE_EXCLUDED
]


def execute_tool(name: str, arguments: dict[str, Any], iface) -> str:
    """Run a tool by name; returns a JSON string for the model (role=tool)."""
    return registry.execute(name, arguments, iface)

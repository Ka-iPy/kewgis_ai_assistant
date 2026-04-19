"""Advanced AI tools — Python exec, plan-and-execute agent, web search."""

from __future__ import annotations

import contextlib
import io
import re
import traceback
import urllib.parse
import urllib.request
from typing import Any

from .helpers import refresh_canvas
from .registry import registry
from .state import WorkflowAgent


# ── qgis_plan_and_execute ────────────────────────────────────────────


@registry.register(
    name="qgis_plan_and_execute",
    description=(
        "Creates a multi-step plan to achieve a complex GIS goal and executes it "
        "automatically. Use for compound tasks like 'buffer roads by 50m then "
        "intersect with buildings layer'."
    ),
    parameters={
        "type": "object",
        "properties": {
            "goal": {
                "type": "string",
                "description": "The GIS task to accomplish, in plain language.",
            },
            "context": {
                "type": "string",
                "description": "Optional extra context (layer names, CRS, constraints).",
            },
        },
        "required": ["goal"],
    },
)
def _tool_plan_and_execute(iface, args: dict[str, Any]) -> dict[str, Any]:
    goal = str(args.get("goal", "")).strip()
    context = str(args.get("context", ""))
    if not goal:
        raise ValueError("goal is required")

    from qgis.core import QgsSettings

    s = QgsSettings()
    s.beginGroup("gaia_alpha")
    url = s.value("api_endpoint", "https://api.openai.com/v1/chat/completions", str)
    api_key = s.value("api_key", "", str)
    model = s.value("model", "gpt-4o-mini", str)
    s.endGroup()

    if not url:
        raise ValueError("API endpoint not configured — open Settings to configure it")

    agent = WorkflowAgent(iface, url, api_key, model)
    return agent.run(goal, context)


# ── web_search ────────────────────────────────────────────────────────


@registry.register(
    name="web_search",
    description="Search the web for GIS info, definitions, or general knowledge not available in the QGIS project.",
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "max_results": {"type": "integer", "default": 5},
        },
        "required": ["query"],
    },
)
def _tool_web_search(iface, args):
    query = args["query"]
    max_results = args.get("max_results", 5)

    url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote(query)}"

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as res:
            html = res.read().decode("utf-8", errors="replace")
            results = []

            title_pattern = re.compile(r'<a[^>]*class="result__a"[^>]*>([^<]+)</a>')
            titles = [
                (m.group(1).strip(), m.start()) for m in title_pattern.finditer(html)
            ]

            snippet_pattern = re.compile(
                r'class="result__snippet"[^>]*>([^<]+(?:<[^>]+>[^<]*)*)</a>'
            )
            for i, (title, pos) in enumerate(titles[:max_results]):
                snippet = ""
                for sm in snippet_pattern.finditer(html):
                    if sm.start() > pos:
                        snippet = re.sub(r"<[^>]+>", " ", sm.group(1)).strip()
                        snippet = " ".join(snippet.split())[:200]
                        break

                clean_title = re.sub(r"<[^>]+>", "", title).strip()
                if clean_title:
                    results.append(
                        {"title": clean_title, "link": "", "snippet": snippet}
                    )

            return {"ok": True, "results": results}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ── qgis_execute_python_code ─────────────────────────────────────────


@registry.register(
    name="qgis_execute_python_code",
    description=(
        "Execute arbitrary Python code in the QGIS PyQGIS environment. "
        "The 'iface' object is provided in the local scope. "
        "Use this tool to perform ANY operation not covered by other specific tools, "
        "including advanced styling, layouts, geometry manipulation, or UI changes. "
        "Use print() to output results or data; the printed stdout will be returned to you. "
        "Allowed modules: qgis.core, qgis.gui, qgis.analysis, processing, math, datetime. "
        "File operations, network access, and system commands are BLOCKED for security."
    ),
    parameters={
        "type": "object",
        "properties": {
            "code": {
                "type": "string",
                "description": "The PyQGIS Python script to execute. Keep under 5000 characters.",
            },
        },
        "required": ["code"],
    },
)
def _tool_execute_python_code(iface, args: dict[str, Any]) -> dict[str, Any]:
    from ..guard_rails import GuardRails

    code = args.get("code", "")
    if not code:
        raise ValueError("No code provided")

    if len(code) > 5000:
        raise ValueError("Code exceeds maximum length of 5000 characters")

    guard = GuardRails()
    violations = guard.validate_code(code)
    if violations:
        violation_msgs = [f"Line {v.line}: {v.message}" for v in violations]
        raise ValueError("Security violation detected:\n" + "\n".join(violation_msgs))

    # -- Import processing safely (it's a top-level module, NOT qgis.core.processing)
    try:
        _processing = __import__("processing")
    except ImportError:
        _processing = None

    # -- Whitelisted builtins available inside exec'd code
    safe_builtins = {
        "len": len,
        "range": range,
        "str": str,
        "int": int,
        "float": float,
        "bool": bool,
        "list": list,
        "dict": dict,
        "tuple": tuple,
        "set": set,
        "min": min,
        "max": max,
        "sum": sum,
        "abs": abs,
        "round": round,
        "sorted": sorted,
        "enumerate": enumerate,
        "zip": zip,
        "map": map,
        "filter": filter,
        "any": any,
        "all": all,
        "isinstance": isinstance,
        "type": type,
        "hasattr": hasattr,
        "getattr": getattr,
        "setattr": setattr,
        "print": print,
    }

    # -- Build a SINGLE namespace used as both globals and locals.
    #    This avoids the Python exec() scoping bug where list-comprehensions
    #    and nested functions look up names in globals only, not locals.
    _qgis_core = __import__("qgis.core", fromlist=["*"])
    exec_globals = {
        "__builtins__": safe_builtins,
        # QGIS objects
        "iface": iface,
        "QgsProject": _qgis_core.QgsProject,
        "QgsVectorLayer": _qgis_core.QgsVectorLayer,
        "QgsFeature": _qgis_core.QgsFeature,
        "QgsGeometry": _qgis_core.QgsGeometry,
        "QgsFields": _qgis_core.QgsFields,
        "QgsField": _qgis_core.QgsField,
        "QgsExpression": _qgis_core.QgsExpression,
        "QgsPointXY": _qgis_core.QgsPointXY,
        "QgsPoint": _qgis_core.QgsPoint,
        "QgsRectangle": _qgis_core.QgsRectangle,
        "QgsWkbTypes": _qgis_core.QgsWkbTypes,
        "QgsSpatialIndex": _qgis_core.QgsSpatialIndex,
        "QgsFeatureRequest": _qgis_core.QgsFeatureRequest,
        "QgsCoordinateReferenceSystem": _qgis_core.QgsCoordinateReferenceSystem,
        "QgsCoordinateTransform": _qgis_core.QgsCoordinateTransform,
        "QgsDistanceArea": _qgis_core.QgsDistanceArea,
        "QgsMapLayerType": _qgis_core.QgsMapLayerType,
        "processing": _processing,
        # stdlib
        "math": __import__("math"),
        "datetime": __import__("datetime"),
        "re": __import__("re"),
        "json": __import__("json"),
    }

    output = io.StringIO()
    error_output = ""

    try:
        with contextlib.redirect_stdout(output):
            exec(code, exec_globals)
    except Exception:
        error_output = traceback.format_exc()

    result_stdout = output.getvalue()[:2000]

    try:
        refresh_canvas(iface)
    except Exception:
        pass

    if error_output:
        return {"ok": False, "stdout": result_stdout, "error": error_output}

    return {"ok": True, "stdout": result_stdout}

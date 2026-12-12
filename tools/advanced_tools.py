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
from .state import WorkflowAgent, script_tracker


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
    provider = s.value("provider", "OpenAI", str)
    s.endGroup()

    if not url:
        raise ValueError("API endpoint not configured — open Settings to configure it")

    agent = WorkflowAgent(iface, url, api_key, model, provider)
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
    from .background import run_io
    return run_io(_search, args)


def _search(args):
    query = args["query"]
    max_results = args.get("max_results", 5)

    url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote(query)}"

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as res:
            page_html = res.read().decode("utf-8", errors="replace")
            results = []

            # Extract title text AND href from result links
            title_pattern = re.compile(
                r'<a[^>]*class="result__a"[^>]*href="([^"]*)"[^>]*>(.*?)</a>',
                re.DOTALL,
            )
            titles = [
                (m.group(2).strip(), m.group(1).strip(), m.start())
                for m in title_pattern.finditer(page_html)
            ]

            snippet_pattern = re.compile(
                r'class="result__snippet"[^>]*>(.*?)</a>',
                re.DOTALL,
            )
            for title_html, raw_href, pos in titles[:max_results]:
                snippet = ""
                for sm in snippet_pattern.finditer(page_html):
                    if sm.start() > pos:
                        snippet = re.sub(r"<[^>]+>", " ", sm.group(1)).strip()
                        snippet = " ".join(snippet.split())[:200]
                        break

                clean_title = re.sub(r"<[^>]+>", "", title_html).strip()

                # Decode actual URL from DuckDuckGo redirect wrapper
                link = ""
                if raw_href:
                    parsed_qs = urllib.parse.parse_qs(
                        urllib.parse.urlparse(raw_href).query
                    )
                    uddg = parsed_qs.get("uddg", [])
                    link = uddg[0] if uddg else raw_href

                if clean_title:
                    results.append(
                        {"title": clean_title, "link": link, "snippet": snippet}
                    )

            return {"ok": True, "results": results}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ── qgis_execute_python_code ─────────────────────────────────────────


def _safe_qt_import(name: str, module: str = "PyQt5.QtCore"):
    """Import a Qt class safely, returning None if unavailable."""
    try:
        mod = __import__(module, fromlist=[name])
        return getattr(mod, name, None)
    except (ImportError, AttributeError):
        return None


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

    # Record the code for user review
    script_tracker.add_script(code, "Execute Python Code")

    # -- Safe __import__ wrapper: only allow whitelisted modules ----------
    _ALLOWED_MODULES = frozenset({
        # QGIS / PyQt
        "qgis", "qgis.core", "qgis.gui", "qgis.analysis", "qgis.utils",
        "PyQt5", "PyQt5.QtCore", "PyQt5.QtGui", "PyQt5.QtWidgets",
        "processing",
        # stdlib safe subset
        "math", "datetime", "re", "json", "collections", "itertools",
        "functools", "operator", "copy", "decimal", "fractions",
        "statistics", "random", "string", "textwrap", "enum",
    })
    _real_import = __import__

    def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
        # Resolve the top-level module being requested
        top = name.split(".")[0]
        if name not in _ALLOWED_MODULES and top not in {
            m.split(".")[0] for m in _ALLOWED_MODULES
        }:
            raise ImportError(
                f"Import of '{name}' is not allowed in the sandbox. "
                f"Allowed: {', '.join(sorted(_ALLOWED_MODULES))}"
            )
        return _real_import(name, globals, locals, fromlist, level)

    # -- Builtins -----------------------------------------------------------
    safe_builtins = {
        # types & constructors
        "bool": bool,
        "int": int,
        "float": float,
        "complex": complex,
        "str": str,
        "bytes": bytes,
        "bytearray": bytearray,
        "list": list,
        "dict": dict,
        "tuple": tuple,
        "set": set,
        "frozenset": frozenset,
        "object": object,
        "type": type,
        "property": property,
        "staticmethod": staticmethod,
        "classmethod": classmethod,
        "super": super,
        # numeric / math
        "abs": abs,
        "round": round,
        "min": min,
        "max": max,
        "sum": sum,
        "pow": pow,
        "divmod": divmod,
        # iterables
        "len": len,
        "range": range,
        "enumerate": enumerate,
        "zip": zip,
        "map": map,
        "filter": filter,
        "sorted": sorted,
        "reversed": reversed,
        "iter": iter,
        "next": next,
        "any": any,
        "all": all,
        "slice": slice,
        # string / repr
        "repr": repr,
        "format": format,
        "chr": chr,
        "ord": ord,
        "hex": hex,
        "bin": bin,
        "oct": oct,
        "ascii": ascii,
        # introspection
        "isinstance": isinstance,
        "issubclass": issubclass,
        "callable": callable,
        "hasattr": hasattr,
        "getattr": getattr,
        "setattr": setattr,
        "delattr": delattr,
        "id": id,
        "dir": dir,
        "vars": vars,
        "hash": hash,
        # IO
        "print": print,
        # import
        "__import__": _safe_import,
        # constants
        "True": True,
        "False": False,
        "None": None,
        # exceptions (needed for try/except and raise in user code)
        "Exception": Exception,
        "BaseException": BaseException,
        "ValueError": ValueError,
        "TypeError": TypeError,
        "KeyError": KeyError,
        "IndexError": IndexError,
        "AttributeError": AttributeError,
        "NameError": NameError,
        "RuntimeError": RuntimeError,
        "StopIteration": StopIteration,
        "NotImplementedError": NotImplementedError,
        "ZeroDivisionError": ZeroDivisionError,
        "ImportError": ImportError,
        "OSError": OSError,
        "IOError": IOError,
        "ArithmeticError": ArithmeticError,
        "LookupError": LookupError,
    }

    # -- QGIS core imports --------------------------------------------------
    _qgis_core = __import__("qgis.core", fromlist=["*"])

    # Import processing safely
    try:
        import processing as _processing_mod
    except ImportError:
        _processing_mod = None

    # -- Build a SINGLE namespace used as both globals and locals.
    #    This avoids the Python exec() scoping bug where list-comprehensions
    #    and nested functions look up names in globals only, not locals.
    exec_globals = {
        "__builtins__": safe_builtins,
        # QGIS objects
        "iface": iface,
        "QgsProject": _qgis_core.QgsProject,
        "QgsVectorLayer": _qgis_core.QgsVectorLayer,
        "QgsRasterLayer": getattr(_qgis_core, "QgsRasterLayer", None),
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
        "QgsMapLayerType": getattr(_qgis_core, "QgsMapLayerType", None),
        "QgsMapLayer": getattr(_qgis_core, "QgsMapLayer", None),
        "QgsProcessingFeedback": getattr(_qgis_core, "QgsProcessingFeedback", None),
        "QgsVectorFileWriter": getattr(_qgis_core, "QgsVectorFileWriter", None),
        "QgsSymbol": getattr(_qgis_core, "QgsSymbol", None),
        "QgsMarkerSymbol": getattr(_qgis_core, "QgsMarkerSymbol", None),
        "QgsLineSymbol": getattr(_qgis_core, "QgsLineSymbol", None),
        "QgsFillSymbol": getattr(_qgis_core, "QgsFillSymbol", None),
        "QgsSingleSymbolRenderer": getattr(_qgis_core, "QgsSingleSymbolRenderer", None),
        "QgsCategorizedSymbolRenderer": getattr(_qgis_core, "QgsCategorizedSymbolRenderer", None),
        "QgsGraduatedSymbolRenderer": getattr(_qgis_core, "QgsGraduatedSymbolRenderer", None),
        "QgsRendererCategory": getattr(_qgis_core, "QgsRendererCategory", None),
        "QgsRendererRange": getattr(_qgis_core, "QgsRendererRange", None),
        "Qgis": getattr(_qgis_core, "Qgis", None),
        "processing": _processing_mod,
        # PyQt5/Qt types commonly needed
        "QVariant": _safe_qt_import("QVariant"),
        "Qt": _safe_qt_import("Qt"),
        "QColor": _safe_qt_import("QColor", "PyQt5.QtGui"),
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

"""Independent scripting tool — execute standalone PyQGIS scripts with broader permissions."""

from __future__ import annotations

import contextlib
import io
import re
import traceback
from typing import Any

from .helpers import refresh_canvas
from .registry import registry
from .state import script_tracker


# Patterns that remain blocked even in the broader scripting context.
_SCRIPT_BLOCKED_PATTERNS = [
    # File system destruction
    (r"rm\s+-rf", "Recursive forced deletion blocked"),
    (r"shutil\.rmtree", "Directory tree deletion blocked"),
    (r"os\.remove\s*\(", "File deletion blocked"),
    (r"os\.unlink\s*\(", "File unlink blocked"),
    (r"os\.rmdir\s*\(", "Directory removal blocked"),
    (r"pathlib.*\.unlink", "Path unlink blocked"),
    (r"pathlib.*\.rmdir", "Path rmdir blocked"),
    # System commands
    (r"subprocess\.", "Subprocess execution blocked"),
    (r"os\.system\s*\(", "Shell execution blocked"),
    (r"os\.exec", "OS exec blocked"),
    (r"os\.popen\s*\(", "OS popen blocked"),
    # Network access
    (r"urllib", "Network requests blocked"),
    (r"requests\.", "HTTP requests blocked"),
    (r"http\.", "HTTP access blocked"),
    (r"socket\.", "Socket access blocked"),
    # QGIS destruction
    (r"QgsProject\.instance\(\)\.removeAllLayers", "Removing all layers blocked"),
    (r"QgsProject\.instance\(\)\.clear\(\)", "Project clearing blocked"),
    (r"\.deleteLater\s*\(", "deleteLater() blocked"),
    # Environment/secrets
    (r"os\.environ", "Environment access blocked"),
    (r"keyring\.", "Keyring access blocked"),
]

_MAX_SCRIPT_LENGTH = 15000
_SCRIPT_TIMEOUT_SECONDS = 60


def _validate_script(code: str) -> list[str]:
    """Check script for blocked patterns, returning violation messages."""
    violations = []
    if len(code) > _MAX_SCRIPT_LENGTH:
        violations.append(f"Script length {len(code)} exceeds maximum {_MAX_SCRIPT_LENGTH}")
        return violations

    for line_num, line in enumerate(code.split("\n"), start=1):
        for pattern, message in _SCRIPT_BLOCKED_PATTERNS:
            if re.search(pattern, line, re.IGNORECASE):
                violations.append(f"Line {line_num}: {message}")
    return violations


def _safe_qt_import(name: str, module: str = "PyQt5.QtCore"):
    """Import a Qt class safely, returning None if unavailable."""
    try:
        mod = __import__(module, fromlist=[name])
        return getattr(mod, name, None)
    except (ImportError, AttributeError):
        return None


@registry.register(
    name="qgis_run_script",
    description=(
        "Execute a standalone PyQGIS script with broader permissions than "
        "qgis_execute_python_code. Designed for multi-step GIS workflows, "
        "processing chains, and autonomous analysis scripts. "
        "Has access to: processing module (run algorithms), os.path (read-only path ops), "
        "tempfile, glob, pathlib (read-only), math, json, datetime, csv, collections. "
        "STILL BLOCKS: file deletion, subprocess, network access, environment vars. "
        "Use print() to output results — all stdout is captured and returned."
    ),
    parameters={
        "type": "object",
        "properties": {
            "script": {
                "type": "string",
                "description": (
                    "The PyQGIS Python script to execute. Has full access to "
                    "processing, iface, and QGIS core classes. Max 15000 characters."
                ),
            },
            "description": {
                "type": "string",
                "description": "Brief description of what this script does (for logging).",
            },
        },
        "required": ["script"],
    },
)
def _tool_run_script(iface, args: dict[str, Any]) -> dict[str, Any]:
    code = str(args.get("script", ""))
    description = str(args.get("description", ""))

    if not code.strip():
        raise ValueError("No script provided")

    # Validate against blocked patterns
    violations = _validate_script(code)
    if violations:
        raise ValueError("Security violation:\n" + "\n".join(violations))

    # Record the script for user review
    script_tracker.add_script(code, description or "QGIS Script")

    # ── Allowed modules ───────────────────────────────────────────────
    # Broader than qgis_execute_python_code — allows os.path, tempfile, etc.
    _ALLOWED_MODULES = frozenset({
        # QGIS / PyQt
        "qgis", "qgis.core", "qgis.gui", "qgis.analysis", "qgis.utils",
        "PyQt5", "PyQt5.QtCore", "PyQt5.QtGui", "PyQt5.QtWidgets",
        "processing",
        # stdlib safe subset — broader than the sandbox
        "math", "datetime", "re", "json", "collections", "itertools",
        "functools", "operator", "copy", "decimal", "fractions",
        "statistics", "random", "string", "textwrap", "enum",
        "csv", "io",
        # File path / temp (read-only intent)
        "os", "os.path", "tempfile", "glob", "pathlib",
        # Numeric
        "struct", "array",
    })
    _real_import = __import__

    def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
        top = name.split(".")[0]
        if name not in _ALLOWED_MODULES and top not in {
            m.split(".")[0] for m in _ALLOWED_MODULES
        }:
            raise ImportError(
                f"Import of '{name}' is not allowed in scripts. "
                f"Allowed top-level: {', '.join(sorted({m.split('.')[0] for m in _ALLOWED_MODULES}))}"
            )
        return _real_import(name, globals, locals, fromlist, level)

    # ── Builtins ──────────────────────────────────────────────────────
    safe_builtins = {
        # types & constructors
        "bool": bool, "int": int, "float": float, "complex": complex,
        "str": str, "bytes": bytes, "bytearray": bytearray,
        "list": list, "dict": dict, "tuple": tuple,
        "set": set, "frozenset": frozenset,
        "object": object, "type": type,
        "property": property, "staticmethod": staticmethod,
        "classmethod": classmethod, "super": super,
        # numeric
        "abs": abs, "round": round, "min": min, "max": max,
        "sum": sum, "pow": pow, "divmod": divmod,
        # iterables
        "len": len, "range": range, "enumerate": enumerate,
        "zip": zip, "map": map, "filter": filter,
        "sorted": sorted, "reversed": reversed,
        "iter": iter, "next": next,
        "any": any, "all": all, "slice": slice,
        # string / repr
        "repr": repr, "format": format,
        "chr": chr, "ord": ord, "hex": hex, "bin": bin, "oct": oct, "ascii": ascii,
        # introspection
        "isinstance": isinstance, "issubclass": issubclass,
        "callable": callable,
        "hasattr": hasattr, "getattr": getattr,
        "setattr": setattr, "delattr": delattr,
        "id": id, "dir": dir, "vars": vars, "hash": hash,
        # IO
        "print": print, "open": open,
        # import
        "__import__": _safe_import,
        # constants
        "True": True, "False": False, "None": None,
        # exceptions
        "Exception": Exception, "BaseException": BaseException,
        "ValueError": ValueError, "TypeError": TypeError,
        "KeyError": KeyError, "IndexError": IndexError,
        "AttributeError": AttributeError, "NameError": NameError,
        "RuntimeError": RuntimeError, "StopIteration": StopIteration,
        "NotImplementedError": NotImplementedError,
        "ZeroDivisionError": ZeroDivisionError,
        "ImportError": ImportError, "OSError": OSError,
        "IOError": IOError, "FileNotFoundError": FileNotFoundError,
        "FileExistsError": FileExistsError,
        "ArithmeticError": ArithmeticError, "LookupError": LookupError,
    }

    # ── Pre-imported QGIS namespace ───────────────────────────────────
    _qgis_core = __import__("qgis.core", fromlist=["*"])

    try:
        import processing as _processing_mod
    except ImportError:
        _processing_mod = None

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
        "QgsRasterBandStats": getattr(_qgis_core, "QgsRasterBandStats", None),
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
        # PyQt5/Qt types
        "QVariant": _safe_qt_import("QVariant"),
        "Qt": _safe_qt_import("Qt"),
        "QColor": _safe_qt_import("QColor", "PyQt5.QtGui"),
        # stdlib
        "math": __import__("math"),
        "datetime": __import__("datetime"),
        "re": __import__("re"),
        "json": __import__("json"),
        "os": __import__("os"),
        "csv": __import__("csv"),
        "tempfile": __import__("tempfile"),
        "glob": __import__("glob"),
        "pathlib": __import__("pathlib"),
    }

    output = io.StringIO()
    error_output = ""

    try:
        with contextlib.redirect_stdout(output):
            exec(code, exec_globals)
    except Exception:
        error_output = traceback.format_exc()

    result_stdout = output.getvalue()[:4000]

    try:
        refresh_canvas(iface)
    except Exception:
        pass

    result: dict[str, Any] = {"ok": not bool(error_output), "stdout": result_stdout}
    if description:
        result["description"] = description
    if error_output:
        result["error"] = error_output

    return result

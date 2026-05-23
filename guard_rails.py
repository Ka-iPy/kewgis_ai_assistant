"""Security guard rails for AI-generated Python code in QGIS console."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from typing import Optional


DANGEROUS_PATTERNS = [
    # File system destruction
    (r"rm\s+-rf", "Recursive forced deletion blocked"),
    (r"del\s+/[fqs]", "Windows recursive deletion blocked"),
    (r"shutil\.rmtree", "Directory tree deletion blocked"),
    (r"os\.remove\s*\(", "File deletion blocked"),
    (r"os\.unlink\s*\(", "File unlink blocked"),
    (r" pathlib.*\.unlink", "Path unlink blocked"),
    (r" pathlib.*\.rmdir", "Path rmdir blocked"),
    # System commands
    (r"os\.system\s*\(", "Shell execution blocked"),
    (r"subprocess\.", "Subprocess execution blocked"),
    (r"exec\s*\(", "exec() blocked"),
    (r"eval\s*\(", "eval() blocked"),
    (r"compile\s*\(", "Dynamic compilation blocked"),
    (r"__import__\s*\(", "Dynamic import blocked"),
    (r"importlib\.", "Importlib blocked"),
    # Network access
    (r"urllib", "Network requests blocked"),
    (r"requests\.", "HTTP requests blocked"),
    (r"http\.", "HTTP access blocked"),
    (r"socket\.", "Socket access blocked"),
    (r"ftplib", "FTP blocked"),
    (r"smtplib", "Email sending blocked"),
    (r"telnetlib", "Telnet blocked"),
    (r"ssh2?\.Connection", "SSH blocked"),
    # QGIS project/database destruction
    (r"QgsProject\.instance\(\)\.removeAllLayers", "Removing all layers blocked"),
    (r"QgsProject\.instance\(\)\.clear\(\)", "Project clearing blocked"),
    (r"\.deleteLater\s*\(", "deleteLater() blocked (use proper cleanup)"),
    (r"QgsProviderRegistry\.", "Provider registry manipulation blocked"),
    # Environment/secrets
    (r"os\.environ", "Environment access blocked"),
    (r"getenv\s*\(", "Environment variables blocked"),
    (r"keyring\.", "Keyring access blocked"),
    (r"cryptography\.", "Cryptography blocked"),
    # Infinite loops / resource exhaustion
    (r"while\s+True\s*:", "Infinite while loop blocked"),
    (r"while\s+1\s*:", "Infinite while loop blocked"),
    (r"for\s+.*\s+in\s+range\s*\(\s*10\d{3,}", "Very large range() blocked"),
    (r"while\s+.*\s+<\s+1\d{6}", "Long-running while loop blocked"),
    # Memory exhaustion
    (
        r"\[\s*\(.*\)\s*for\s+.*\s+in\s+.*\s+for.*\s+in",
        "Nested list comprehension may cause memory issues",
    ),
    (r"\*\s*\*\s*10\s*\*\s*\*\s*10", "Exponential calculation blocked"),
    # SQLite direct access
    (r"sqlite3\.connect", "Direct SQLite connection blocked"),
    (
        r"\.execute\s*\(\s*['\"](DROP|DELETE|TRUNCATE)",
        "SQL destructive operations blocked",
    ),
]

MAX_FEATURES_PER_OPERATION = 100000
MAX_CODE_LENGTH = 15000
MAX_EXECUTION_TIME_SECONDS = 30
MAX_MEMORY_MB = 500

# Processing algorithm prefixes that are safe for AI-initiated execution.
SAFE_PROCESSING_PREFIXES = [
    "gaia_arcgeek:",
    "native:",
    "qgis:",
    "gdal:",
    "grass7:",
    "grass:",
    "saga:",
]


@dataclass
class GuardRailsConfig:
    allow_file_read: bool = False
    allow_file_write: bool = False
    allow_network: bool = False
    max_features: int = MAX_FEATURES_PER_OPERATION
    max_code_length: int = MAX_CODE_LENGTH
    max_execution_time: int = MAX_EXECUTION_TIME_SECONDS
    allowed_layers: list[str] = field(default_factory=list)
    blocked_modules: list[str] = field(
        default_factory=lambda: [
            "os",
            "subprocess",
            "urllib",
            "requests",
            "http",
            "socket",
            "ftplib",
            "smtplib",
            "telnetlib",
            "paramiko",
            "cryptography",
            "keyring",
            "sqlite3",
            "threading",
            "multiprocessing",
        ]
    )


class GuardRailsViolation(Exception):
    def __init__(self, message: str, pattern: str, line: Optional[int] = None):
        self.message = message
        self.pattern = pattern
        self.line = line
        super().__init__(f"[Line {line}] {message}" if line else message)


class ResourceLimitExceeded(Exception):
    def __init__(self, resource: str, limit: int, actual: int):
        self.resource = resource
        self.limit = limit
        self.actual = actual
        super().__init__(f"{resource} limit exceeded: {actual} > {limit}")


class GuardRails:
    def __init__(self, config: Optional[GuardRailsConfig] = None):
        self.config = config or GuardRailsConfig()
        self._local = threading.local()

    def validate_code(self, code: str) -> list[GuardRailsViolation]:
        violations = []

        if len(code) > self.config.max_code_length:
            violations.append(
                GuardRailsViolation(
                    f"Code length {len(code)} exceeds maximum {self.config.max_code_length}",
                    "code_length",
                    line=1,
                )
            )
            return violations

        lines = code.split("\n")
        for line_num, line in enumerate(lines, start=1):
            for pattern, message in DANGEROUS_PATTERNS:
                if re.search(pattern, line, re.IGNORECASE):
                    violations.append(
                        GuardRailsViolation(message, pattern, line=line_num)
                    )

            for blocked_mod in self.config.blocked_modules:
                if re.search(rf"^\s*import\s+{blocked_mod}", line, re.MULTILINE):
                    violations.append(
                        GuardRailsViolation(
                            f"Import of '{blocked_mod}' is not allowed",
                            f"import {blocked_mod}",
                            line=line_num,
                        )
                    )
                if re.search(rf"^\s*from\s+{blocked_mod}\s+import", line, re.MULTILINE):
                    violations.append(
                        GuardRailsViolation(
                            f"Import from '{blocked_mod}' is not allowed",
                            f"from {blocked_mod}",
                            line=line_num,
                        )
                    )

        return violations

    def check_layer_access(self, layer_name: str) -> bool:
        if not self.config.allowed_layers:
            return True
        return layer_name in self.config.allowed_layers

    def check_feature_count(self, count: int) -> bool:
        return count <= self.config.max_features

    def safe_execute(
        self, code: str, context: dict
    ) -> tuple[bool, str, list[GuardRailsViolation]]:
        violations = self.validate_code(code)
        if violations:
            return False, "", violations

        try:
            safe_globals = {
                "__builtins__": {
                    "len": len,
                    "range": range,
                    "print": print,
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
                    "open": None,
                    "input": None,
                },
                "QgsProject": None,
                "QgsVectorLayer": None,
                "QgsFeature": None,
                "QgsGeometry": None,
                "QgsFields": None,
                "QgsField": None,
                "QgsExpression": None,
                "QgsPointXY": None,
                "QgsPoint": None,
                "QgsRectangle": None,
                "QgsWkbTypes": None,
                "QgsMapLayer": None,
                "QgsSpatialIndex": None,
                "QgsFeatureRequest": None,
                "processing": None,
            }

            safe_globals.update(context)

            exec(code, safe_globals)
            return True, "Code executed successfully", []

        except Exception as e:
            return False, str(e), []

    def create_safe_layer_context(self, iface) -> dict:
        from qgis.core import (
            Qgis,
            Qt,
            QVariant,
        )

        context = {
            "iface": iface,
            "QgsProject": __import__("qgis.core", fromlist=["QgsProject"]).QgsProject,
            "QgsVectorLayer": __import__(
                "qgis.core", fromlist=["QgsVectorLayer"]
            ).QgsVectorLayer,
            "QgsFeature": __import__("qgis.core", fromlist=["QgsFeature"]).QgsFeature,
            "QgsGeometry": __import__(
                "qgis.core", fromlist=["QgsGeometry"]
            ).QgsGeometry,
            "QgsFields": __import__("qgis.core", fromlist=["QgsFields"]).QgsFields,
            "QgsField": __import__("qgis.core", fromlist=["QgsField"]).QgsField,
            "QgsExpression": __import__(
                "qgis.core", fromlist=["QgsExpression"]
            ).QgsExpression,
            "QgsPointXY": __import__("qgis.core", fromlist=["QgsPointXY"]).QgsPointXY,
            "QgsPoint": __import__("qgis.core", fromlist=["QgsPoint"]).QgsPoint,
            "QgsRectangle": __import__(
                "qgis.core", fromlist=["QgsRectangle"]
            ).QgsRectangle,
            "QgsWkbTypes": __import__(
                "qgis.core", fromlist=["QgsWkbTypes"]
            ).QgsWkbTypes,
            "QgsMapLayer": __import__(
                "qgis.core", fromlist=["QgsMapLayer"]
            ).QgsMapLayer,
            "QgsSpatialIndex": __import__(
                "qgis.core", fromlist=["QgsSpatialIndex"]
            ).QgsSpatialIndex,
            "QgsFeatureRequest": __import__(
                "qgis.core", fromlist=["QgsFeatureRequest"]
            ).QgsFeatureRequest,
            "processing": __import__("qgis.core", fromlist=["processing"]).processing,
            "QVariant": QVariant,
            "Qgis": Qgis,
            "Qt": Qt,
        }

        return context


DEFAULT_GUARD_RAILS = GuardRails()


def validate_python_code(code: str) -> list[GuardRailsViolation]:
    return DEFAULT_GUARD_RAILS.validate_code(code)


def execute_safe_python(
    code: str, context: dict
) -> tuple[bool, str, list[GuardRailsViolation]]:
    return DEFAULT_GUARD_RAILS.safe_execute(code, context)

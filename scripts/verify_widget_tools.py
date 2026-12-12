"""Run Gaia's regression checks using a QGIS-enabled Python interpreter."""
from pathlib import Path
import subprocess
import sys


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    raise SystemExit(subprocess.call(
        [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q", "tests/test_workflows.py::test_ui_state_and_widgets"],
        cwd=root,
    ))

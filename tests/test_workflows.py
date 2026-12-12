"""Exercise the registered handlers with an isolated Qt window, project and profile."""

import json
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from qgis.PyQt.QtWidgets import QAction, QComboBox, QLineEdit, QMainWindow, QPushButton
from qgis.core import QgsProcessingParameterDefinition, QgsProcessingParameterString, Qgis

from ..arcgeek_provider import ARCGEEK_ALGORITHMS
from ..tools import TOOLS, dependency_manager, execute_tool, python_tools, registry
from ..tools.run_context import GaiaProcessingFeedback
from ..tools.state import script_tracker


def test_registry_and_parameters(tool):
    names = [schema["function"]["name"] for schema in TOOLS]
    assert len(names) == len(set(names)) == len(registry.handlers)
    assert "geoai_fetch_satellite_imagery" in names
    assert len(ARCGEEK_ALGORITHMS) == 24
    for algorithm in ARCGEEK_ALGORITHMS:
        result = tool("run_arcgeek_tool", algorithm=algorithm)
        assert result["parameters"], algorithm
        for param in result["parameters"]:
            assert param["name"] and param["type"] and type(param["optional"]) is bool


def test_parameter_flags_and_feedback(tool, monkeypatch):
    flags = getattr(Qgis, "ProcessingParameterFlag", None)
    advanced = flags.Advanced if flags else QgsProcessingParameterDefinition.FlagAdvanced
    param = QgsProcessingParameterString("advanced")
    param.setFlags(param.flags() | advanced)
    optional = QgsProcessingParameterString("optional", optional=True)
    alg = Mock()
    alg.parameterDefinitions.return_value = [param, optional]
    monkeypatch.setitem(ARCGEEK_ALGORITHMS, "fixture", {"class": lambda: alg, "label": "Test"})
    result = tool("run_arcgeek_tool", algorithm="fixture")
    assert [p["optional"] for p in result["parameters"]] == [False, True]
    feedback = GaiaProcessingFeedback().feedback
    feedback.pushInfo("Processing")
    feedback.setProgress(60)
    assert feedback.progress() == 60


def test_script_recording(tool):
    script_tracker.clear()
    try:
        assert "one" in tool("run_script", script="print('one')", description="first")["stdout"]
        assert "two" in tool("execute_python_code", code="print('two')")["stdout"]
        assert [s["code"] for s in script_tracker.get_scripts()] == ["print('one')", "print('two')"]
    finally:
        script_tracker.clear()


def test_managed_install_only(tool, tmp_path, monkeypatch):
    python = tmp_path / "managed" / "bin" / "python"
    monkeypatch.setattr(dependency_manager, "_get_venv_python", lambda: str(python))
    jobs = []
    main = threading.get_ident()

    def simulate(executable, packages, cancel):
        assert threading.get_ident() != main
        jobs.append((executable, packages))
        return {"ok": True}

    monkeypatch.setattr(python_tools, "_install", simulate)
    tool("install_python_dependency", False, packages=["six"])
    python.parent.mkdir(parents=True)
    python.touch()
    tool("install_python_dependency", False, packages=["six"], use_venv=False)
    tool("install_python_dependency", packages=["six"])
    assert jobs == [(str(python), ["six"])]


def test_package_probe_uses_managed_interpreter(tmp_path, monkeypatch):
    path = tmp_path / "managed-python"
    path.touch()
    monkeypatch.setattr(dependency_manager, "_get_venv_python", lambda: str(path))
    probe = Mock(return_value={"torch", "deepforest"})
    monkeypatch.setattr(dependency_manager, "_probe", probe)
    state = dependency_manager.capabilities()
    assert state["deepforest"] == []
    assert "samgeo" in state["samgeo"]
    assert probe.call_args.args[0] == str(path)


@pytest.fixture
def window(app):
    root = QMainWindow()
    root.setObjectName("TestWindow")
    action = QAction("&Demo...", root)
    action.setObjectName("testAction")
    root.addAction(action)
    button = QPushButton("Button", root)
    button.setObjectName("testButton")
    line = QLineEdit(root)
    line.setObjectName("testText")
    combo = QComboBox(root)
    combo.setObjectName("testCombo")
    combo.addItems(["one", "two"])
    root.show()
    app.processEvents()
    iface = SimpleNamespace(mainWindow=lambda: root)

    def invoke(name, **args):
        result = json.loads(execute_tool("qgis_" + name, args, iface))
        assert result["ok"], result
        return result

    yield invoke, action, button, line, combo
    root.close()
    root.deleteLater()


def test_ui_actions(window):
    invoke, action, *_ = window
    triggered = Mock()
    action.triggered.connect(triggered)
    assert invoke("list_actions", filter_text="demo")["count"] == 1
    for key in ("Demo", "testAction"):
        invoke("trigger_action", identifier=key)
    assert triggered.call_count == 2


def test_ui_state_and_widgets(window):
    invoke, _, button, line, combo = window
    clicked = Mock()
    button.clicked.connect(clicked)
    assert not invoke("ui_state")["has_modal"]
    assert "testButton" in json.dumps(invoke("list_widgets")["tree"])
    invoke("click_widget", identifier="testButton")
    clicked.assert_called_once()
    invoke("set_widget_text", identifier="testText", text="Hello")
    assert line.text() == "Hello"
    invoke("select_combobox_item", identifier="testCombo", item_text="two")
    assert combo.currentText() == "two"

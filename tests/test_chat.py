import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from qgis.PyQt.QtCore import Qt, QTimer

from .. import ai_client
from ..ai_worker import AiWorker
from ..ai_dock import AiAssistantDock, _sanitize_history, _build_system_prompt
from ..tool_results import ResultPages
from ..tools import SIMPLE_MODE_TOOLS, TOOLS
from ..tools.background import run_io
from ..tools.state import WorkflowAgent
from ..tools.run_context import is_cancel_requested


def reply(text, calls=()):
    return SimpleNamespace(assistant_message={"role": "assistant", "content": text}, tool_calls=calls)


def until(app, condition):
    timeout = time.monotonic() + 4
    while not condition() and time.monotonic() < timeout:
        app.processEvents()
        time.sleep(0.002)
    app.processEvents()
    assert condition()


def test_immediate_delivery_and_wrong_id(monkeypatch, app):
    tc = ai_client.ToolCall("1", "qgis_list_layers", "{}")
    chat = Mock(side_effect=[reply("", [tc]), reply("complete")])
    monkeypatch.setattr(ai_client, "chat_completion", chat)
    worker = AiWorker("", "", "", "OpenAI", [], TOOLS, [])
    accepted = []

    def respond(call_id, name, args):
        accepted.append(worker.deliver_tool_result("2", '{"ok":false}'))
        accepted.append(worker.deliver_tool_result(call_id, '{"ok":true}'))

    worker.request_tool.connect(respond, Qt.ConnectionType.DirectConnection)
    results = []
    worker.finished_ok.connect(results.append)
    worker.start()
    try:
        until(app, lambda: bool(results))
        assert accepted == [False, True] and results[0][-1]["content"] == "complete"
    finally:
        worker.cancel()
        assert worker.wait(1000)


@pytest.mark.parametrize("operation", ["_clear_chat", "_on_cancel", "shutdown"])
def test_no_late_updates(monkeypatch, app, operation):
    start, release = threading.Event(), threading.Event()

    def delayed(*a, **kw):
        start.set()
        release.wait(3)
        return reply("late reply")

    monkeypatch.setattr(ai_client, "chat_completion", delayed)
    dock = AiAssistantDock(Mock())
    dock._read_config = lambda: ("mock", "", "mock", "OpenAI", False, False, False)
    dock.input.setPlainText("message")
    dock._on_send()
    assert start.wait(1)
    try:
        getattr(dock, operation)()
        until(app, lambda: dock._worker is None)
        assert not is_cancel_requested()
        if operation == "_clear_chat":
            assert not dock._messages
    finally:
        release.set()
    app.processEvents()
    assert "late reply" not in dock.log.toPlainText()
    dock.deleteLater()


def test_event_loop_responsive(app):
    tick = threading.Event()
    QTimer.singleShot(5, tick.set)
    assert run_io(tick.wait, 1)


def test_pages_are_json_and_lossless():
    pages = ResultPages(512)
    text = json.dumps({"ok": True, "layer_id": "abc", "data": ["a😀\n" * 700]}, ensure_ascii=False)
    page = json.loads(pages.encode(text))
    recovered = ""
    while True:
        assert page["layer_id"] == "abc"
        recovered += page["chunk"]
        if page["next_offset"] is None:
            break
        page = json.loads(pages.read(page["result_id"], page["next_offset"]))
    assert recovered == text


def test_history_simple_mode():
    history = [{"role": "user", "content": "previous task"}]
    history.extend(
        [
            {"role": "assistant", "content": "", "tool_calls": [{}]},
            {"role": "tool", "content": '{"ok":true,"layer_id":"my_result"}'},
        ]
        * 15
    )
    history.append({"role": "user", "content": "now style it"})
    cleaned = _sanitize_history(history)
    assert cleaned[0] == history[0] and "my_result" in cleaned[1]["content"]
    assert cleaned[-1] == history[-1]
    assert len(SIMPLE_MODE_TOOLS) < len(TOOLS) // 2
    assert "qgis_run_script" not in _build_system_prompt(False, True, False)


@pytest.mark.parametrize("result,expected", [({"ok": False}, False), ({"status": "ok"}, True)])
def test_workflow_result(result, expected):
    agent = WorkflowAgent(None, "mock", "", "model")
    agent.plan = lambda *a: [{"tool": "qgis_list_layers"}] * 2
    agent.execute_step = Mock(return_value=result)
    agent.verify = Mock(return_value=True)
    assert agent.run("example", "")["ok"] is expected
    assert agent.execute_step.call_count == (2 if expected else 1)
    assert agent.verify.called is expected


def test_planner_preserves_provider_and_rejects_ambiguous_answer(monkeypatch):
    agent = WorkflowAgent(None, "mock", "", "model", "Claude")
    chat = Mock(side_effect=[reply('[{"tool":"qgis_list_layers"}]'), reply("not true")])
    monkeypatch.setattr(ai_client, "chat_completion", chat)
    result = agent.run("list layers", "")
    assert not result["ok"] and result["completed_steps"] == 1
    assert all(call.kwargs["provider"] == "Claude" for call in chat.call_args_list)
    assert "qgis_get_features" in chat.call_args_list[0].args[3][1]["content"]


def test_plan_validated_before_edits():
    agent = WorkflowAgent(None, "mock", "", "model")
    agent.plan = lambda *a: [{"tool": "qgis_list_layers"}, {"tool": "qgis_plan_and_execute"}]
    agent.execute_step = Mock()
    assert not agent.run("goal", "")["ok"]
    agent.execute_step.assert_not_called()


@pytest.mark.parametrize("provider", ["Claude", "OpenAI", "Gemini", "Custom"])
def test_actual_planner_provider_routing(monkeypatch, provider):
    from qgis.core import QgsProject

    payloads = []
    steps = [
        {
            "tool": "qgis_create_memory_layer",
            "args": {"name": "sites", "geometry_type": "point", "crs_authid": "EPSG:4326"},
        },
        {
            "tool": "qgis_add_wkt_features",
            "args": {"layer_name": "sites", "features": [{"wkt": "POINT(3 35)"}]},
        },
    ]

    def service(url, headers, data, timeout):
        payload = json.loads(data)
        payloads.append(payload)
        assert url == "fixture" and payload["model"] == "test-model"
        answer = json.dumps(steps) if len(payloads) == 1 else "true"
        if provider == "Claude":
            assert "system" in payload
            return json.dumps({"content": [{"type": "text", "text": answer}]})
        assert payload["messages"][0]["role"] == "system"
        return json.dumps({"choices": [{"message": {"role": "assistant", "content": answer}}]})

    monkeypatch.setattr(ai_client, "_http_post", service)
    agent = WorkflowAgent(None, "fixture", "", "test-model", provider)
    result = agent.run("Create a point layer with a site", "")
    assert result["ok"], result
    assert len(payloads) == 2
    assert QgsProject.instance().mapLayersByName("sites")[0].featureCount() == 1


@pytest.mark.parametrize(
    "failure",
    [
        {"status": "ok", "features": 4},
        {"ok": True, "status": "partial"},
        {"status": "ok", "no_detections": True, "features": 0},
    ],
)
def test_missing_output_stops_dependents(failure):
    agent = WorkflowAgent(None, "fixture", "", "model")
    agent.plan = lambda *args: [
        {"tool": "geoai_detect_trees", "args": {"layer_name": "raster"}},
        {"tool": "qgis_list_layers"},
    ]
    agent.execute_step = Mock(return_value=failure)
    agent.verify = Mock(return_value=True)
    result = agent.run("goal", "")
    assert not result["ok"] and len(result["history"]) == 1
    agent.execute_step.assert_called_once()
    agent.verify.assert_not_called()


def test_plan_nested_arguments_validated_before_first_operation():
    agent = WorkflowAgent(None, "fixture", "", "model")
    agent.plan = lambda *args: [
        {"tool": "qgis_list_layers"},
        {"tool": "qgis_add_wkt_features", "args": {"layer_name": "a", "features": [{}]}},
    ]
    agent.execute_step = Mock()
    outcome = agent.run("goal", "")
    assert not outcome["ok"] and "wkt" in outcome["error"]
    agent.execute_step.assert_not_called()


def test_earliest_unique_output_survives_long_turn():
    history = [{"role": "user", "content": "build layers"}]
    history.extend(
        {"role": "tool", "content": json.dumps({"ok": True, "layer_id": f"generated-{i}"})}
        for i in range(18)
    )
    history.append({"role": "user", "content": "style the first one"})
    assert "generated-0" in _sanitize_history(history)[1]["content"]

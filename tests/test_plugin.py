from unittest.mock import Mock
from qgis.core import QgsProject
from qgis.gui import QgsMapCanvas, QgsLayerTreeView
from qgis.PyQt.QtWidgets import QMainWindow

from ..plugin import GaiaAlphaPlugin
from ..settings_dialog import SettingsDialog
from ..tools.state import tracker


def test_plugin_lifecycle_and_setup(app, monkeypatch, tool):
    iface = Mock()
    iface.mainWindow.return_value = QMainWindow()
    iface.mapCanvas.return_value = QgsMapCanvas(iface.mainWindow())
    iface.layerTreeView.return_value = QgsLayerTreeView(iface.mainWindow())
    plugin = GaiaAlphaPlugin(iface)
    plugin.initGui()
    try:
        from qgis.utils import plugins
        from qgis.core import Qgis

        monkeypatch.setitem(plugins, "gaia_fixture", plugin)
        plugin._on_message_received("fixture", "GAIA", Qgis.Info)
        assert tool("get_log_messages", tag="GAIA")["messages"][-1]["message"] == "fixture"
        assert plugin.provider and len(plugin.provider.algorithms()) == 24
        assert any(a.text() == "GeoAI Setup" for a in plugin.arcgeek_actions)
        from ..tools import dependency_manager

        monkeypatch.setattr(dependency_manager, "_get_venv_python", lambda: "/missing/python")
        dialog = SettingsDialog(plugin.dock)
        assert "Setup needed" in dialog._geoai_status_label.text()
        dialog._open_geoai_setup()
        assert plugin.panels._deps_dock
        tracker.push("fixture", lambda: None)
        plugin.dock._messages.append({"role": "user", "content": "earlier"})
        QgsProject.instance().clear()
        assert tracker.latest is None and not plugin.dock._messages
    finally:
        plugin.unload()
        app.processEvents()

import os

from typing import Optional

from qgis.PyQt.QtCore import QObject, Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction

from .ai_dock import AiAssistantDock


class KewGISAiAssistantPlugin(QObject):
    def __init__(self, iface):
        super().__init__()
        self.iface = iface
        self.dock: Optional[AiAssistantDock] = None
        self.action: Optional[QAction] = None
        self.plugin_dir = os.path.dirname(__file__)

    def initGui(self):
        icon_path = os.path.join(self.plugin_dir, "icons", "icon.svg")
        icon = QIcon(icon_path) if os.path.isfile(icon_path) else QIcon()

        self.action = QAction(
            icon, self.tr("KewGIS AI Assistant"), self.iface.mainWindow()
        )
        self.action.setObjectName("KewGISAiAssistantAction")
        self.action.setCheckable(True)
        self.action.setToolTip(self.tr("Show or hide the AI assistant dock"))
        self.action.triggered.connect(self._toggle_dock)

        self.iface.addPluginToMenu(self.tr("&KewGIS AI"), self.action)

        self.dock = AiAssistantDock(self.iface, self.iface.mainWindow())
        self.dock.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
        self.dock.visibilityChanged.connect(self._dock_visibility_changed)
        self.dock.hide()

    def _dock_visibility_changed(self, visible: bool):
        if self.action is not None:
            self.action.blockSignals(True)
            self.action.setChecked(visible)
            self.action.blockSignals(False)

    def _toggle_dock(self, checked: bool):
        if self.dock is None:
            return
        if checked:
            self.dock.show()
            self.dock.raise_()
        else:
            self.dock.hide()

    def unload(self):
        if self.dock is not None:
            self.dock.visibilityChanged.disconnect(self._dock_visibility_changed)
            self.iface.removeDockWidget(self.dock)
            self.dock.deleteLater()
            self.dock = None

        if self.action is not None:
            self.iface.removePluginMenu(self.tr("&KewGIS AI"), self.action)
            self.action.deleteLater()
            self.action = None

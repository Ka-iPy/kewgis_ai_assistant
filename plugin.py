# GAIA-alpha Plugin for QGIS
# Copyright (C) 2026 GAIA
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with this program; if not, write to the Free Software Foundation, Inc.,
# 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.

import os

from typing import Any, Optional

from qgis.core import (
    QgsApplication,
    QgsLayerTreeNode,
    QgsMapLayer,
    QgsWkbTypes,
    QgsProject,
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction

from .ai_dock import AiAssistantDock
from .arcgeek_provider import ARCGEEK_ALGORITHMS, GaiaArcGeekProvider
from .scripts.basemap_manager import BasemapManager
from .scripts.go_to_xy import GoToXYDialog
from .scripts.screen_capture import run_screen_capture
from .geoai_panels import GeoAIPanels, PANELS
from .tools.state import tracker, script_tracker


class GaiaAlphaPlugin:
    """Main plugin class — AI Assistant dock + ArcGeek Calculator tools."""

    def __init__(self, iface):
        self.iface = iface
        self.plugin_dir = os.path.dirname(__file__)
        self.panels = GeoAIPanels(iface)
        project = QgsProject.instance()
        self._project_reset = getattr(project, "aboutToBeCleared", project.cleared)
        self._project_reset.connect(self._reset_project)
        self._tree_menu = self._legacy_action = None

        # AI dock
        self.dock: Optional[AiAssistantDock] = None
        self.dock_action: Optional[QAction] = None

        # ArcGeek state
        self.provider: Optional[GaiaArcGeekProvider] = None
        self.arcgeek_actions: list[QAction] = []
        self.context_menu_actions: list[QAction] = []
        self.go_to_xy_dialog: Optional[GoToXYDialog] = None

        # Log collection
        self.log_history: list[dict[str, Any]] = []
        QgsApplication.messageLog().messageReceived.connect(self._on_message_received)

    # ------------------------------------------------------------------
    # Icon helper
    # ------------------------------------------------------------------

    def _arcgeek_icon(self, filename: str) -> QIcon:
        path = os.path.join(self.plugin_dir, "icons", "arcgeek", filename)
        return QIcon(path) if os.path.isfile(path) else QIcon()

    # ------------------------------------------------------------------
    # initGui
    # ------------------------------------------------------------------

    def initGui(self):
        # ---- AI Assistant dock toggle ----
        icon_path = os.path.join(self.plugin_dir, "icons", "icon.svg")
        icon = QIcon(icon_path) if os.path.isfile(icon_path) else QIcon()

        self.dock_action = QAction(icon, self.tr("GAIA-alpha"), self.iface.mainWindow())
        self.dock_action.setObjectName("GaiaAlphaAction")
        self.dock_action.setCheckable(True)
        self.dock_action.setToolTip(self.tr("Show or hide the AI assistant dock"))
        self.dock_action.triggered.connect(self._toggle_dock)
        self.iface.addPluginToMenu(self.tr("&GAIA"), self.dock_action)

        self.dock = AiAssistantDock(self.iface, self.iface.mainWindow())
        self.dock.setup_geoai = self.panels.show_setup
        self.dock.geoai_panels = self.panels
        self.dock.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
        self.dock.visibilityChanged.connect(self._dock_visibility_changed)
        self.dock.hide()

        # ---- ArcGeek Processing Provider ----
        self.provider = GaiaArcGeekProvider()
        QgsApplication.processingRegistry().addProvider(self.provider)

        # ---- ArcGeek menu items (submenu under &GAIA) ----
        self._build_arcgeek_menu()

        # ---- Context menus ----
        tree = self.iface.layerTreeView()
        self._tree_menu = getattr(tree, "contextMenuAboutToShow", None)
        self._legacy_action = None
        if self._tree_menu is not None:
            self._tree_menu.connect(self._add_layer_menu_items)
        else:
            # QGIS 3.22 exposes the layer context menu through QgisInterface only.
            self._legacy_action = QAction(self.tr("Calculate geometry"), self.iface.mainWindow())
            self._legacy_action.triggered.connect(self._run_layer_calculator)
            self.iface.addCustomActionForLayerType(
                self._legacy_action, self.tr("GAIA"), QgsMapLayer.VectorLayer, True
            )
        self.iface.mapCanvas().contextMenuAboutToShow.connect(self._add_map_menu_items)

    # ------------------------------------------------------------------
    # ArcGeek submenu builder
    # ------------------------------------------------------------------

    def _build_arcgeek_menu(self):
        menu_label = self.tr("&GAIA")

        # Helper to create & register an action
        def _add(label: str, callback, icon_file: str):
            action = QAction(
                self._arcgeek_icon(icon_file), label, self.iface.mainWindow()
            )
            action.triggered.connect(callback)
            self.iface.addPluginToMenu(menu_label, action)
            self.arcgeek_actions.append(action)
            return action

        def _sep():
            sep = QAction(self.iface.mainWindow())
            sep.setSeparator(True)
            self.iface.addPluginToMenu(menu_label, sep)
            self.arcgeek_actions.append(sep)

        _add("GeoAI Setup", self.panels.show_setup, "")
        for key, label in PANELS.items():
            action = _add(label, getattr(self.panels, f"toggle_{key}_dock"), "")
            action.setCheckable(True)
            setattr(self.panels, f"{key}_action", action)
        _sep()

        # --- Geometric & Coordinate Tools ---
        _add("Calculate Point Coordinates", self._run("coordinate"), "calculate_xy.png")
        _add("Calculate Line Geometry", self._run("line"), "calculate_length.png")
        _add("Calculate Polygon Geometry", self._run("polygon"), "calculate_area.png")
        _add("Calculate Angles", self._run("angles"), "calculate_angles.png")
        _add(
            "Extract Ordered Points from Polygons",
            self._run("polygon_to_points"),
            "order_point.png",
        )
        _add(
            "Lines to Ordered Points",
            self._run("lines_to_ordered_points"),
            "lines_to_points.png",
        )
        _add(
            "Azimuth and Distance from Coordinates and Table",
            self._run("calculate_line"),
            "calculate_line.png",
        )
        _add(
            "Export to CSV (Excel compatible)",
            self._run("export_to_csv"),
            "export_csv.png",
        )
        _add(
            "Tree Planting Pattern Generator",
            self._run("tree_planting_pattern"),
            "tree_planting.png",
        )
        _sep()

        # --- Hydrological Analysis ---
        _add(
            "Stream Network with Order",
            self._run("watershed_stream"),
            "watershed_network.png",
        )
        _add(
            "Watershed Basin Delineation",
            self._run("watershed_basin"),
            "watershed_basin.png",
        )
        _add(
            "Watershed Morphometric Analysis",
            self._run("basin_analysis"),
            "watershed_morfo.png",
        )
        _add(
            "Multiple Basin Delineation by Points",
            self._run("multiple_basin_delineation"),
            "watershed_basin.png",
        )
        _add("Global Curve Number", self._run("global_cn"), "global_cn.png")
        _sep()

        # --- Land Analysis & Raster ---
        _add(
            "Land Use Change Detection",
            self._run("land_use_change"),
            "land_use_change.png",
        )
        _add("Weighted Sum", self._run("weighted_sum"), "weighted_sum.png")
        _add(
            "Least Cost Path Finder",
            self._run("least_cost_path"),
            "least_cost_path.png",
        )
        _add("Dam Flood Simulation", self._run("dam_flood_simulation"), "dam_flood.png")
        _add("Kriging Analysis", self._run("kriging_analysis"), "kriging.png")
        _sep()

        # --- Terrain & CAD ---
        _add(
            "Export Contours to 3D CAD",
            self._run("contour_export"),
            "contour_export3DCAD.png",
        )
        _add(
            "Optimized Parcel Division",
            self._run("optimized_parcel_division"),
            "parcel_division.png",
        )
        _sep()

        # --- Visualization & Utilities ---
        _add(
            "Topographic Profile", self._run("topographic_profile"), "topo_profile.png"
        )
        _add(
            "Manage Basemaps (Google, Bing, Esri)",
            self._run_basemap_manager,
            "basemap.png",
        )
        _add("Screen Capture", self._run_screen_capture, "screen_capture.png")
        _add(
            "Satellite Index Calculator",
            self._run("satellite_index"),
            "satellite_index.png",
        )
        _add(
            "Enhanced Image Classification",
            self._run("enhanced_classification"),
            "classification.png",
        )
        _sep()

        # --- Navigation ---
        _add("Go to XY", self._run_go_to_xy, "gotoXY.png")
        _sep()

    # ------------------------------------------------------------------
    # Algorithm launcher (opens the Processing dialog)
    # ------------------------------------------------------------------

    def _run(self, algorithm_key: str):
        """Return a callback that opens the Processing dialog for the given algorithm."""

        def callback():
            from qgis import processing

            alg_class = ARCGEEK_ALGORITHMS[algorithm_key]["class"]
            processing.execAlgorithmDialog(alg_class())

        return callback

    # ------------------------------------------------------------------
    # Standalone launchers
    # ------------------------------------------------------------------

    def _run_basemap_manager(self):
        dialog = BasemapManager(self.iface)
        try:
            dialog.exec()
        except AttributeError:
            dialog.exec_()

    def _run_screen_capture(self):
        run_screen_capture(self.iface)

    def _run_go_to_xy(self):
        if self.go_to_xy_dialog is None:
            self.go_to_xy_dialog = GoToXYDialog(self.iface, self.iface.mainWindow())
        self.go_to_xy_dialog.show()

    # ------------------------------------------------------------------
    # AI dock helpers
    # ------------------------------------------------------------------

    def _dock_visibility_changed(self, visible: bool):
        if self.dock_action is not None:
            self.dock_action.blockSignals(True)
            self.dock_action.setChecked(visible)
            self.dock_action.blockSignals(False)

    def _toggle_dock(self, checked: bool):
        if self.dock is None:
            return
        if checked:
            self.dock.show()
            self.dock.raise_()
        else:
            self.dock.hide()

    # ------------------------------------------------------------------


    def _reset_project(self):
        tracker.clear()
        script_tracker.clear()
        if self.dock is not None:
            self.dock._clear_chat()

    # Context menus
    # ------------------------------------------------------------------

    def _run_layer_calculator(self):
        layer = self.iface.activeLayer()
        if layer is not None and layer.type() == QgsMapLayer.VectorLayer:
            key = {QgsWkbTypes.PointGeometry: "coordinate", QgsWkbTypes.LineGeometry: "line",
                   QgsWkbTypes.PolygonGeometry: "polygon"}.get(layer.geometryType())
            if key:
                self._run(key)()

    def _add_layer_menu_items(self, menu):
        # Clean up previous actions
        for action in self.context_menu_actions[:]:
            try:
                if action in menu.actions():
                    menu.removeAction(action)
                self.context_menu_actions.remove(action)
            except RuntimeError:
                self.context_menu_actions.remove(action)
            except Exception:
                pass

        current_node = self.iface.layerTreeView().currentNode()
        if not (
            isinstance(current_node, QgsLayerTreeNode)
            and current_node.nodeType() == QgsLayerTreeNode.NodeLayer
        ):
            return

        layer = self.iface.layerTreeView().currentLayer()
        if layer is None or layer.type() != QgsMapLayer.VectorLayer:
            return

        geom_type = layer.geometryType()

        def _ctx_action(label, alg_key, icon_file):
            action = QAction(self._arcgeek_icon(icon_file), label, menu)
            action.triggered.connect(lambda: self._run(alg_key)())
            self._insert_context_action(menu, action)

        if geom_type == QgsWkbTypes.PointGeometry:
            _ctx_action("Calculate XY Coordinates", "coordinate", "calculate_xy.png")
        elif geom_type == QgsWkbTypes.LineGeometry:
            _ctx_action("Calculate Length", "line", "calculate_length.png")
        elif geom_type == QgsWkbTypes.PolygonGeometry:
            _ctx_action("Calculate Area and Perimeter", "polygon", "calculate_area.png")

    def _insert_context_action(self, menu, action):
        insert_pos = 0
        for i, existing in enumerate(menu.actions()):
            if existing.isSeparator() or existing.menu():
                insert_pos = i
                break
        actions = menu.actions()
        menu.insertAction(
            actions[insert_pos] if insert_pos < len(actions) else None, action
        )
        self.context_menu_actions.append(action)

    def _add_map_menu_items(self, menu):
        action = QAction(self._arcgeek_icon("gotoXY.png"), "Go to XY", menu)
        action.triggered.connect(self._run_go_to_xy)
        menu.addAction(action)

    # ------------------------------------------------------------------
    # tr helper (for plugins without QObject)
    # ------------------------------------------------------------------

    @staticmethod
    def tr(msg: str) -> str:
        from qgis.PyQt.QtCore import QCoreApplication

        return QCoreApplication.translate("GaiaAlphaPlugin", msg)

    # ------------------------------------------------------------------
    # Log listener
    # ------------------------------------------------------------------

    def _on_message_received(self, message, tag, level):
        from datetime import datetime
        
        # Keep only the last 500 messages to avoid memory issues
        if len(self.log_history) >= 500:
            self.log_history.pop(0)
            
        self.log_history.append({
            "timestamp": datetime.now().isoformat(),
            "message": message,
            "tag": tag,
            "level": getattr(level, "value", level)
        })

    def get_log_history(self) -> list[dict[str, Any]]:
        return self.log_history

    # ------------------------------------------------------------------
    # Unload
    # ------------------------------------------------------------------

    def unload(self):
        self._project_reset.disconnect(self._reset_project)
        QgsApplication.messageLog().messageReceived.disconnect(self._on_message_received)
        tracker.clear()
        script_tracker.clear()
        # AI dock
        if self.dock is not None:
            self.dock.shutdown()
            self.dock.visibilityChanged.disconnect(self._dock_visibility_changed)
            self.iface.removeDockWidget(self.dock)
            self.dock.deleteLater()
            self.dock = None
        self.panels.unload()

        if self.dock_action is not None:
            self.iface.removePluginMenu(self.tr("&GAIA"), self.dock_action)
            self.dock_action.deleteLater()
            self.dock_action = None

        # ArcGeek actions
        menu_label = self.tr("&GAIA")
        for action in self.arcgeek_actions:
            self.iface.removePluginMenu(menu_label, action)
            action.deleteLater()
        self.arcgeek_actions.clear()

        # Processing provider
        # The underlying C++ object may already have been destroyed (e.g. during
        # a plugin reload or when QGIS is shutting down), in which case
        # removeProvider() raises RuntimeError. Guard against that so the rest
        # of unload() can still run cleanly.
        if self.provider is not None:
            try:
                QgsApplication.processingRegistry().removeProvider(self.provider)
            except RuntimeError:
                pass
            self.provider = None

        # GoToXY dialog
        if self.go_to_xy_dialog:
            self.go_to_xy_dialog.close()
            self.go_to_xy_dialog = None

        # Context menus
        if self._legacy_action is not None:
            self.iface.removeCustomActionForLayerType(self._legacy_action)
            self._legacy_action.deleteLater()
            self._legacy_action = None
        if self._tree_menu is not None:
            try:
                self._tree_menu.disconnect(self._add_layer_menu_items)
            except (TypeError, RuntimeError):
                pass
        try:
            self.iface.mapCanvas().contextMenuAboutToShow.disconnect(
                self._add_map_menu_items
            )
        except Exception:
            pass

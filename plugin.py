import os

from typing import Optional

from qgis.core import (
    Qgis,
    QgsApplication,
    QgsLayerTreeNode,
    QgsMapLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction, QMenu

from .ai_dock import AiAssistantDock
from .arcgeek_provider import ARCGEEK_ALGORITHMS, GaiaArcGeekProvider
from .scripts.basemap_manager import BasemapManager
from .scripts.go_to_xy import GoToXYDialog
from .scripts.screen_capture import run_screen_capture
from .geoai_panels import ensure_geoai_plugin_importable


class GaiaAlphaPlugin:
    """Main plugin class — AI Assistant dock + ArcGeek Calculator tools."""

    def __init__(self, iface):
        self.iface = iface
        self.plugin_dir = os.path.dirname(__file__)

        # AI dock
        self.dock: Optional[AiAssistantDock] = None
        self.dock_action: Optional[QAction] = None

        # ArcGeek state
        self.provider: Optional[GaiaArcGeekProvider] = None
        self.arcgeek_actions: list[QAction] = []
        self.context_menu_actions: list[QAction] = []
        self.go_to_xy_dialog: Optional[GoToXYDialog] = None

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
        version = Qgis.QGIS_VERSION_INT
        try:
            self.iface.layerTreeView().contextMenuAboutToShow.disconnect(
                self._add_layer_menu_items
            )
        except Exception:
            pass

        if version >= 30000:
            self.iface.layerTreeView().contextMenuAboutToShow.connect(
                self._add_layer_menu_items
            )
        else:
            self.iface.layerTreeView().layerTreeContextMenuAboutToShow.connect(
                self._add_layer_menu_items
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

        def _sep():
            sep = QAction(self.iface.mainWindow())
            sep.setSeparator(True)
            self.iface.addPluginToMenu(menu_label, sep)
            self.arcgeek_actions.append(sep)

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

    # Context menus
    # ------------------------------------------------------------------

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
    # Unload
    # ------------------------------------------------------------------

    def unload(self):
        # AI dock
        if self.dock is not None:
            self.dock.visibilityChanged.disconnect(self._dock_visibility_changed)
            self.iface.removeDockWidget(self.dock)
            self.dock.deleteLater()
            self.dock = None

        if self.dock_action is not None:
            self.iface.removePluginMenu(self.tr("&GAIA"), self.dock_action)
            self.dock_action.deleteLater()
            self.dock_action = None

        # ArcGeek actions
        menu_label = self.tr("&GAIA")
        for action in self.arcgeek_actions:
            self.iface.removePluginMenu(menu_label, action)
        self.arcgeek_actions.clear()

        # Processing provider
        if self.provider is not None:
            QgsApplication.processingRegistry().removeProvider(self.provider)
            self.provider = None

        # GoToXY dialog
        if self.go_to_xy_dialog:
            self.go_to_xy_dialog.close()
            self.go_to_xy_dialog = None

        # Context menus
        try:
            self.iface.layerTreeView().contextMenuAboutToShow.disconnect(
                self._add_layer_menu_items
            )
        except Exception:
            pass
        try:
            self.iface.mapCanvas().contextMenuAboutToShow.disconnect(
                self._add_map_menu_items
            )
        except Exception:
            pass

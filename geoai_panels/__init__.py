"""Expose the bundled GeoAI panels through Gaia's menu, with one installer."""
from ..geoai.qgis_plugin.geoai import GeoAIPlugin
from ..tools.dependency_manager import capabilities

PANELS = {
    "moondream": "Moondream",
    "segmentation": "Semantic Segmentation",
    "instance_segmentation": "Instance Segmentation",
    "samgeo": "Segment Anything",
    "deepforest": "DeepForest",
    "water_segmentation": "Water Segmentation",
}


class GeoAIPanels(GeoAIPlugin):
    def show_setup(self):
        self._pending_dock_action = None
        self._show_deps_install_dock()

    def _ensure_dependencies(self, action_name):
        try:
            missing = capabilities().get(action_name)
        except (OSError, RuntimeError, ValueError) as exc:
            self.iface.messageBar().pushWarning("GeoAI", str(exc))
            return False
        if missing == []:
            return True
        getattr(self, f"{action_name}_action").setChecked(False)
        self._pending_dock_action = action_name
        self._show_deps_install_dock()
        return False

    def _on_install_finished(self, success, message):
        if self._deps_dock:
            self._deps_dock.show_complete_ui(success, message)
        pending = self._pending_dock_action
        self._pending_dock_action = None
        if success and pending:
            getattr(self, f"toggle_{pending}_dock")()

    def unload(self):
        worker = self._deps_install_worker
        if worker and worker.isRunning():
            worker.cancel()
            worker.progress.disconnect(self._on_install_progress)
            worker.finished.disconnect(self._on_install_finished)
            # Keep the native thread alive through cooperative cancellation.
            worker.setParent(self.iface.mainWindow())
            self._deps_install_worker = None
        super().unload()

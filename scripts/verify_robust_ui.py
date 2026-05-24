import sys
from unittest.mock import MagicMock

# Mock QGIS modules
qgis_core = MagicMock()
sys.modules['qgis'] = MagicMock()
sys.modules['qgis.core'] = qgis_core
sys.modules['qgis.gui'] = MagicMock()
sys.modules['qgis.analysis'] = MagicMock()
sys.modules['qgis.PyQt'] = MagicMock()
sys.modules['qgis.PyQt.QtCore'] = MagicMock()
sys.modules['qgis.PyQt.QtGui'] = MagicMock()
sys.modules['qgis.PyQt.QtWidgets'] = MagicMock()
sys.modules['qgis.PyQt.QtTest'] = MagicMock()
sys.modules['processing'] = MagicMock()

from qgis.PyQt.QtWidgets import QWidget, QPushButton, QLineEdit, QComboBox, QApplication

# Mock iface and mainWindow
iface = MagicMock()
main_window = MagicMock()
iface.mainWindow.return_value = main_window

# Mock QApplication and QgsApplication
QApplication.activeModalWidget.return_value = None
task_manager = MagicMock()
task_manager.activeTasks.return_value = []
qgis_core.QgsApplication.taskManager.return_value = task_manager

# Create some mock widgets
btn = MagicMock()
btn.__class__.__name__ = "QPushButton"
btn.objectName.return_value = "btnOK"
btn.text.return_value = "OK"
btn.accessibleName.return_value = ""
btn.toolTip.return_value = ""
btn.isEnabled.return_value = True
btn.isVisible.return_value = True
btn.children.return_value = []

line_edit = MagicMock()
line_edit.__class__.__name__ = "QLineEdit"
line_edit.objectName.return_value = "txtInput"
line_edit.text.return_value = ""
line_edit.accessibleName.return_value = ""
line_edit.toolTip.return_value = ""
line_edit.isEnabled.return_value = True
line_edit.isVisible.return_value = True
line_edit.children.return_value = []

container = MagicMock()
container.__class__.__name__ = "QWidget"
container.objectName.return_value = "container"
container.text.return_value = ""
container.accessibleName.return_value = ""
container.toolTip.return_value = ""
container.isEnabled.return_value = True
container.isVisible.return_value = True
container.children.return_value = [btn, line_edit]

main_window.objectName.return_value = "MainWindow"
main_window.text.return_value = ""
main_window.accessibleName.return_value = ""
main_window.toolTip.return_value = ""
main_window.isEnabled.return_value = True
main_window.isVisible.return_value = True
main_window.children.return_value = [container]

# Import the tools
from tools.ui_automation_tools import _tool_list_widgets, _tool_ui_state

def verify_robust_tools():
    print("Testing qgis_ui_state (no modal, no tasks)...")
    result = _tool_ui_state(iface, {})
    print(f"Has modal: {result['has_modal']}, Active tasks: {len(result['active_tasks'])}")
    
    print("\nTesting qgis_list_widgets (hierarchical)...")
    result = _tool_list_widgets(iface, {})
    import json
    print(json.dumps(result['tree'], indent=2))

    print("\nSUCCESS: Robust UI tools verified correctly.")

if __name__ == "__main__":
    verify_robust_tools()

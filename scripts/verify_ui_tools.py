import sys
from unittest.mock import MagicMock

# Mock QGIS modules
sys.modules['qgis'] = MagicMock()
sys.modules['qgis.core'] = MagicMock()
sys.modules['qgis.gui'] = MagicMock()
sys.modules['qgis.analysis'] = MagicMock()
sys.modules['qgis.PyQt'] = MagicMock()
sys.modules['qgis.PyQt.QtCore'] = MagicMock()
sys.modules['qgis.PyQt.QtGui'] = MagicMock()
sys.modules['qgis.PyQt.QtWidgets'] = MagicMock()
sys.modules['processing'] = MagicMock()

from qgis.PyQt.QtWidgets import QAction

# Mock iface and mainWindow
iface = MagicMock()
main_window = MagicMock()
iface.mainWindow.return_value = main_window

# Create some mock actions
action1 = MagicMock()
action1.text.return_value = "&About QGIS"
action1.objectName.return_value = "mActionAbout"
action1.isEnabled.return_value = True
action1.isVisible.return_value = True

action2 = MagicMock()
action2.text.return_value = "Add &PostGIS Layer..."
action2.objectName.return_value = "mActionAddPostgisLayer"
action2.isEnabled.return_value = True
action2.isVisible.return_value = True

main_window.findChildren.return_value = [action1, action2]

# Import the tools
from tools.ui_tools import _tool_list_actions, _tool_trigger_action

def verify_ui_tools():
    print("Testing qgis_list_actions...")
    result = _tool_list_actions(iface, {})
    print(f"Found {result['count']} actions.")
    for a in result['actions']:
        print(f"  - {a['text']} ({a['object_name']})")
        
    print("\nTesting qgis_trigger_action (by text)...")
    result = _tool_trigger_action(iface, {"identifier": "About QGIS"})
    print(result['message'])
    action1.trigger.assert_called_once()
    
    print("\nTesting qgis_trigger_action (by object name)...")
    result = _tool_trigger_action(iface, {"identifier": "mActionAddPostgisLayer"})
    print(result['message'])
    action2.trigger.assert_called_once()

    print("\nSUCCESS: UI tools verified correctly.")

if __name__ == "__main__":
    verify_ui_tools()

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

# Mock QApplication
QApplication.activeModalWidget.return_value = None

# Create some mock widgets
btn = MagicMock()
btn.__class__.__name__ = "QPushButton"
btn.objectName.return_value = "btnOK"
btn.text.return_value = "OK"
btn.isEnabled.return_value = True
btn.isVisible.return_value = True

line_edit = MagicMock()
line_edit.__class__.__name__ = "QLineEdit"
line_edit.objectName.return_value = "txtInput"
line_edit.text.return_value = ""
line_edit.isEnabled.return_value = True
line_edit.isVisible.return_value = True

combo = MagicMock()
combo.__class__.__name__ = "QComboBox"
combo.objectName.return_value = "cmbOptions"
combo.currentText.return_value = "Option 1"
combo.findText.return_value = 1
combo.isEnabled.return_value = True
combo.isVisible.return_value = True

main_window.findChildren.return_value = [btn, line_edit, combo]

# Import the tools
from tools.ui_automation_tools import _tool_list_widgets, _tool_click_widget, _tool_set_widget_text, _tool_select_combobox_item

def verify_widget_tools():
    print("Testing qgis_list_widgets...")
    result = _tool_list_widgets(iface, {})
    print(f"Found {result['count']} widgets.")
    for w in result['widgets']:
        print(f"  - {w['class']} ({w['object_name']}): '{w['text']}'")
        
    print("\nTesting qgis_click_widget...")
    result = _tool_click_widget(iface, {"identifier": "btnOK"})
    print(result['message'])
    
    print("\nTesting qgis_set_widget_text...")
    result = _tool_set_widget_text(iface, {"identifier": "txtInput", "text": "Hello"})
    print(result['message'])
    line_edit.setText.assert_called_with("Hello")
    
    print("\nTesting qgis_select_combobox_item...")
    result = _tool_select_combobox_item(iface, {"identifier": "cmbOptions", "item_text": "Option 2"})
    print(result['message'])
    combo.setCurrentIndex.assert_called_with(1)

    print("\nSUCCESS: Widget tools verified correctly.")

if __name__ == "__main__":
    verify_widget_tools()

"""Tools for full Qt widget automation in QGIS."""

from __future__ import annotations

from typing import Any
from qgis.PyQt.QtWidgets import QApplication, QWidget, QPushButton, QLineEdit, QComboBox, QCheckBox, QDialog, QAbstractButton
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtTest import QTest

from .registry import registry

@registry.register(
    name="qgis_ui_state",
    description=(
        "Get the current state of the QGIS UI, including active modal dialogs "
        "and running background tasks. Use this to detect if QGIS is waiting "
        "for user input in a popup or if a processing algorithm is still running."
    ),
    parameters={
        "type": "object",
        "properties": {},
    },
)
def _tool_ui_state(iface, args: dict[str, Any]) -> dict[str, Any]:
    from qgis.core import QgsApplication
    
    state = {
        "ok": True,
        "has_modal": False,
        "active_tasks": []
    }
    
    # Check for modal dialogs
    active_modal = QApplication.activeModalWidget()
    if active_modal:
        state["has_modal"] = True
        state["modal_info"] = {
            "class": active_modal.__class__.__name__,
            "object_name": active_modal.objectName(),
            "window_title": getattr(active_modal, "windowTitle", lambda: "")(),
        }
        
    # Check for background tasks
    task_manager = QgsApplication.taskManager()
    if task_manager:
        for task in task_manager.activeTasks():
            state["active_tasks"].append({
                "description": task.description(),
                "status": task.status(),
                "progress": task.progress()
            })
            
    return state

def _build_widget_tree(widget: QWidget, depth: int = 0, max_depth: int = 5) -> dict | None:
    """Recursively build a filtered tree of actionable widgets."""
    if depth > max_depth:
        return None
        
    cls_name = widget.__class__.__name__
    
    # Extract useful text
    text = ""
    if hasattr(widget, "text") and callable(widget.text):
        text = widget.text()
    elif hasattr(widget, "currentText") and callable(widget.currentText):
        text = widget.currentText()
    elif hasattr(widget, "title") and callable(widget.title):
        text = widget.title()
        
    text = text.replace("&", "") if text else ""
    obj_name = widget.objectName()
    acc_name = widget.accessibleName()
    
    # Determine if this widget is "interesting" (actionable or informational)
    is_interesting = False
    interesting_classes = ["QPushButton", "QToolButton", "QCheckBox", "QRadioButton", 
                           "QLineEdit", "QTextEdit", "QComboBox", "QSpinBox", "QDoubleSpinBox",
                           "QSlider", "QDial", "QListView", "QTreeView", "QTableView",
                           "QLabel", "QGroupBox", "QTabWidget", "QDialog"]
                           
    if any(cls_name.endswith(c) for c in interesting_classes) or obj_name or text or acc_name:
        is_interesting = True

    children_data = []
    for child in widget.children():
        if hasattr(child, "isVisible") and callable(child.isVisible) and child.isVisible():
            child_tree = _build_widget_tree(child, depth + 1, max_depth)
            if child_tree:
                children_data.append(child_tree)
                
    # If it's not interesting and has no interesting children, drop it
    if not is_interesting and not children_data:
        return None
        
    # If it's just a structural container with one interesting child, flatten it
    if not is_interesting and len(children_data) == 1:
        return children_data[0]

    data = {
        "class": cls_name,
    }
    if obj_name: data["object_name"] = obj_name
    if text: data["text"] = text
    if acc_name: data["accessible_name"] = acc_name
    if widget.toolTip(): data["tooltip"] = widget.toolTip()
    if not widget.isEnabled(): data["enabled"] = False
    
    if children_data:
        data["children"] = children_data
        
    return data

@registry.register(
    name="qgis_list_widgets",
    description=(
        "List child widgets of the main window or the active modal dialog. "
        "Returns a hierarchical tree of actionable widgets (buttons, inputs, etc.). "
        "Use this to discover the UI structure before interacting."
    ),
    parameters={
        "type": "object",
        "properties": {
            "target": {
                "type": "string",
                "description": "Target to search: 'main' (default) or 'modal' (active modal dialog).",
                "enum": ["main", "modal"]
            },
            "max_depth": {
                "type": "integer",
                "description": "Maximum depth of the widget tree to return (default 5).",
                "default": 5
            }
        },
    },
)
def _tool_list_widgets(iface, args: dict[str, Any]) -> dict[str, Any]:
    if iface is None:
        raise ValueError("iface not available")

    target = args.get("target", "main")
    max_depth = args.get("max_depth", 5)
    
    if target == "modal":
        root = QApplication.activeModalWidget()
        if not root:
            return {"ok": False, "error": "No active modal dialog found."}
    else:
        root = iface.mainWindow()

    tree = _build_widget_tree(root, max_depth=max_depth)
    
    return {
        "ok": True,
        "target": target,
        "tree": tree or {}
    }

def _find_widget(root: QWidget, identifier: str) -> QWidget | None:
    """Helper to find a widget by object name or text."""
    identifier_clean = identifier.replace("&", "").replace("...", "").strip().lower()
    
    for widget in root.findChildren(QWidget):
        if widget.objectName() == identifier:
            return widget
            
        text = ""
        if hasattr(widget, "text") and callable(widget.text):
            text = widget.text()
        elif hasattr(widget, "currentText") and callable(widget.currentText):
            text = widget.currentText()
            
        if text and text.replace("&", "").replace("...", "").strip().lower() == identifier_clean:
            return widget
            
    return None

@registry.register(
    name="qgis_click_widget",
    description="Simulate a mouse click on a widget (e.g., QPushButton, QCheckBox) by its object name or text.",
    parameters={
        "type": "object",
        "properties": {
            "identifier": {"type": "string", "description": "Object name or text of the widget."},
            "target": {"type": "string", "description": "'main' or 'modal'", "default": "main"}
        },
        "required": ["identifier"],
    },
)
def _tool_click_widget(iface, args: dict[str, Any]) -> dict[str, Any]:
    target = args.get("target", "main")
    root = QApplication.activeModalWidget() if target == "modal" else iface.mainWindow()
    if not root:
        return {"ok": False, "error": f"No root widget found for target '{target}'."}

    widget = _find_widget(root, str(args["identifier"]))
    if not widget:
        return {"ok": False, "error": f"Widget '{args['identifier']}' not found."}
        
    if not widget.isEnabled() or not widget.isVisible():
        return {"ok": False, "error": f"Widget '{args['identifier']}' is disabled or invisible."}

    # Prefer direct API over QTest if possible
    if hasattr(widget, "click") and callable(widget.click):
        widget.click()
    else:
        QTest.mouseClick(widget, Qt.LeftButton)
        
    QApplication.processEvents() # Allow UI to update
    return {"ok": True, "message": f"Clicked widget '{args['identifier']}'."}

@registry.register(
    name="qgis_set_widget_text",
    description="Set the text of an input widget (e.g., QLineEdit, QTextEdit) by its object name.",
    parameters={
        "type": "object",
        "properties": {
            "identifier": {"type": "string", "description": "Object name of the widget."},
            "text": {"type": "string", "description": "The text to set."},
            "target": {"type": "string", "description": "'main' or 'modal'", "default": "main"}
        },
        "required": ["identifier", "text"],
    },
)
def _tool_set_widget_text(iface, args: dict[str, Any]) -> dict[str, Any]:
    target = args.get("target", "main")
    root = QApplication.activeModalWidget() if target == "modal" else iface.mainWindow()
    if not root:
        return {"ok": False, "error": f"No root widget found for target '{target}'."}

    widget = _find_widget(root, str(args["identifier"]))
    if not widget:
        return {"ok": False, "error": f"Widget '{args['identifier']}' not found."}

    if not widget.isEnabled() or not widget.isVisible():
        return {"ok": False, "error": f"Widget '{args['identifier']}' is disabled or invisible."}

    if hasattr(widget, "setText") and callable(widget.setText):
        widget.setText(str(args["text"]))
        # Simulate Enter key to trigger editingFinished signals
        QTest.keyClick(widget, Qt.Key_Return)
        QApplication.processEvents()
        return {"ok": True, "message": f"Set text on '{args['identifier']}'."}
    else:
        return {"ok": False, "error": f"Widget '{args['identifier']}' does not support setText()."}

@registry.register(
    name="qgis_select_combobox_item",
    description="Select an item in a QComboBox by its text or index.",
    parameters={
        "type": "object",
        "properties": {
            "identifier": {"type": "string", "description": "Object name of the combo box."},
            "item_text": {"type": "string", "description": "Text of the item to select."},
            "target": {"type": "string", "description": "'main' or 'modal'", "default": "main"}
        },
        "required": ["identifier", "item_text"],
    },
)
def _tool_select_combobox_item(iface, args: dict[str, Any]) -> dict[str, Any]:
    target = args.get("target", "main")
    root = QApplication.activeModalWidget() if target == "modal" else iface.mainWindow()
    if not root:
        return {"ok": False, "error": f"No root widget found for target '{target}'."}

    widget = _find_widget(root, str(args["identifier"]))
    if not widget:
        return {"ok": False, "error": f"Widget '{args['identifier']}' not found."}

    if not widget.isEnabled() or not widget.isVisible():
        return {"ok": False, "error": f"Widget '{args['identifier']}' is disabled or invisible."}

    if widget.__class__.__name__ == "QComboBox":
        index = widget.findText(str(args["item_text"]))
        if index >= 0:
            widget.setCurrentIndex(index)
            widget.activated.emit(index)  # Trigger signals
            QApplication.processEvents()
            return {"ok": True, "message": f"Selected '{args['item_text']}' in '{args['identifier']}'."}
        else:
            return {"ok": False, "error": f"Item '{args['item_text']}' not found in combo box."}
    else:
        return {"ok": False, "error": f"Widget '{args['identifier']}' is not a QComboBox."}

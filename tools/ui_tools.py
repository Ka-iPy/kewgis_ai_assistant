"""Tools for interacting with QGIS UI actions (menus, toolbars, etc.)."""

from __future__ import annotations

from typing import Any
from qgis.PyQt.QtWidgets import QAction

from .registry import registry

@registry.register(
    name="qgis_list_actions",
    description=(
        "List all available QAction objects in the QGIS main window. "
        "Use this to discover menu items, toolbar buttons, and their internal names."
    ),
    parameters={
        "type": "object",
        "properties": {
            "filter_text": {
                "type": "string",
                "description": "Optional substring to filter actions by their visible text.",
            }
        },
    },
)
def _tool_list_actions(iface, args: dict[str, Any]) -> dict[str, Any]:
    if iface is None:
        raise ValueError("iface not available")

    filter_text = str(args.get("filter_text", "")).lower()
    actions = []
    
    # Search for all QAction children of the main window
    for action in iface.mainWindow().findChildren(QAction):
        text = action.text().replace("&", "")  # Remove keyboard shortcuts
        if not text and not action.objectName():
            continue
            
        if filter_text and filter_text not in text.lower() and filter_text not in action.objectName().lower():
            continue
            
        actions.append({
            "text": text,
            "object_name": action.objectName(),
            "tooltip": action.toolTip(),
            "enabled": action.isEnabled(),
            "visible": action.isVisible(),
        })

    # Sort by text and limit results to avoid overwhelming the model
    actions.sort(key=lambda x: x["text"])
    
    return {
        "ok": True,
        "count": len(actions),
        "actions": actions[:100],  # Return top 100 matches
        "note": "Showing top 100 matches. Use filter_text to narrow down." if len(actions) > 100 else ""
    }

@registry.register(
    name="qgis_trigger_action",
    description=(
        "Trigger a QGIS action by its text or object name. "
        "This is equivalent to a user clicking a menu item or button."
    ),
    parameters={
        "type": "object",
        "properties": {
            "identifier": {
                "type": "string",
                "description": "The exact text or object name of the action to trigger.",
            }
        },
        "required": ["identifier"],
    },
)
def _tool_trigger_action(iface, args: dict[str, Any]) -> dict[str, Any]:
    if iface is None:
        raise ValueError("iface not available")

    identifier = str(args["identifier"])
    
    # Try to find the action
    found_action = None
    identifier_clean = identifier.replace("&", "").replace("...", "").strip().lower()
    
    for action in iface.mainWindow().findChildren(QAction):
        text = action.text().replace("&", "").replace("...", "").strip().lower()
        if text == identifier_clean or action.objectName() == identifier:
            found_action = action
            break
            
    if not found_action:
        return {"ok": False, "error": f"Action '{identifier}' not found."}
        
    if not found_action.isEnabled():
        return {"ok": False, "error": f"Action '{identifier}' is found but currently disabled."}

    # Trigger the action
    found_action.trigger()
    
    return {
        "ok": True,
        "message": f"Action '{identifier}' triggered successfully."
    }

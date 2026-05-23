"""QGIS environment introspection tools — discover providers, algorithms, plugins."""

from __future__ import annotations

import sys
from typing import Any

from .registry import registry


# ── qgis_introspect ──────────────────────────────────────────────────


@registry.register(
    name="qgis_introspect",
    description=(
        "Return a comprehensive snapshot of the current QGIS environment: "
        "QGIS version, Python version, OS, all registered processing providers "
        "(with algorithm counts), and all installed plugins (with version and status). "
        "Call this FIRST when you need to discover what tools, providers, or "
        "algorithms are available before attempting to run them."
    ),
    parameters={
        "type": "object",
        "properties": {
            "include_plugins": {
                "type": "boolean",
                "description": "Include installed plugins list. Default true.",
                "default": True,
            },
            "include_providers": {
                "type": "boolean",
                "description": "Include processing providers list. Default true.",
                "default": True,
            },
        },
        "required": [],
    },
)
def _tool_qgis_introspect(iface, args: dict[str, Any]) -> dict[str, Any]:
    import platform

    from qgis.core import Qgis, QgsApplication

    result: dict[str, Any] = {
        "ok": True,
        "qgis_version": Qgis.QGIS_VERSION,
        "python_version": sys.version.split()[0],
        "os": platform.system(),
    }

    # ── Processing providers ──────────────────────────────────────────
    include_providers = args.get("include_providers", True)
    if include_providers:
        try:
            from qgis.core import QgsApplication as _App

            reg = _App.processingRegistry()
            providers = []
            for prov in reg.providers():
                providers.append(
                    {
                        "id": prov.id(),
                        "name": prov.name(),
                        "algorithm_count": len(prov.algorithms()),
                        "active": prov.isActive(),
                    }
                )
            providers.sort(key=lambda p: p["id"])
            result["processing_providers"] = providers
            result["total_algorithms"] = sum(p["algorithm_count"] for p in providers)
        except Exception as e:
            result["processing_providers_error"] = str(e)

    # ── Installed plugins ─────────────────────────────────────────────
    include_plugins = args.get("include_plugins", True)
    if include_plugins:
        try:
            from qgis.utils import plugins, active_plugins

            plugin_list = []
            # active_plugins is a list of active plugin names
            active_set = set(active_plugins) if active_plugins else set()

            # Try to get all plugins from the plugin manager
            try:
                plugin_manager = iface.pluginManagerInterface()
                if plugin_manager:
                    # Use metadata if available
                    for name in sorted(active_set):
                        info = {"name": name, "active": True}
                        try:
                            meta = plugin_manager.pluginMetadata(name)
                            if meta:
                                info["version"] = meta.get("version", "unknown")
                        except Exception:
                            pass
                        plugin_list.append(info)
                else:
                    for name in sorted(active_set):
                        plugin_list.append({"name": name, "active": True})
            except Exception:
                # Fallback: just list active plugins
                for name in sorted(active_set):
                    plugin_list.append({"name": name, "active": True})

            result["plugins"] = plugin_list
        except Exception as e:
            result["plugins_error"] = str(e)

    return result


# ── qgis_search_algorithms ───────────────────────────────────────────


@registry.register(
    name="qgis_search_algorithms",
    description=(
        "Search all available QGIS processing algorithms by keyword. "
        "Searches across algorithm ID, display name, group, short description, "
        "and provider name. Use this to find the exact algorithm ID before "
        "calling qgis_run_processing. NOT restricted to any topic — works for "
        "any algorithm (hydrology, raster, vector, GRASS, SAGA, GDAL, etc.). "
        "Examples: keyword='flow accumulation', keyword='r.watershed', "
        "keyword='slope', keyword='buffer'."
    ),
    parameters={
        "type": "object",
        "properties": {
            "keyword": {
                "type": "string",
                "description": (
                    "Search term to match against algorithm ID, name, group, "
                    "description, and provider. Case-insensitive."
                ),
            },
            "provider": {
                "type": "string",
                "description": (
                    "Optional: filter results to a specific provider ID "
                    "(e.g. 'grass7', 'saga', 'native', 'gdal', 'qgis', 'gaia_arcgeek'). "
                    "Leave empty to search all providers."
                ),
            },
            "max_results": {
                "type": "integer",
                "description": "Maximum results to return (default 50).",
                "default": 50,
            },
        },
        "required": ["keyword"],
    },
)
def _tool_search_algorithms(iface, args: dict[str, Any]) -> dict[str, Any]:
    from qgis.core import QgsApplication

    keyword = str(args.get("keyword", "")).strip().lower()
    provider_filter = str(args.get("provider", "")).strip().lower()
    max_results = int(args.get("max_results", 50))

    if not keyword:
        raise ValueError("keyword is required")

    reg = QgsApplication.processingRegistry()
    matches = []

    for alg in reg.algorithms():
        # Build searchable text from all relevant fields
        alg_id = alg.id().lower()
        alg_name = alg.displayName().lower()
        alg_group = alg.group().lower() if alg.group() else ""
        alg_provider = alg.provider().id().lower() if alg.provider() else ""
        alg_provider_name = alg.provider().name().lower() if alg.provider() else ""

        # Optional short description
        try:
            alg_desc = alg.shortDescription().lower() if alg.shortDescription() else ""
        except Exception:
            alg_desc = ""

        # Provider filter
        if provider_filter and alg_provider != provider_filter:
            continue

        # Keyword search across all fields
        searchable = f"{alg_id} {alg_name} {alg_group} {alg_provider_name} {alg_desc}"
        if keyword not in searchable:
            continue

        # Build parameter summary
        params = []
        try:
            for param in alg.parameterDefinitions():
                params.append(
                    {
                        "name": param.name(),
                        "type": param.type(),
                        "description": (param.description() or "")[:100],
                    }
                )
        except Exception:
            pass

        matches.append(
            {
                "id": alg.id(),
                "name": alg.displayName(),
                "group": alg.group() or "",
                "provider": alg_provider,
                "provider_name": alg.provider().name() if alg.provider() else "",
                "parameters": params,
            }
        )

        if len(matches) >= max_results:
            break

    return {
        "ok": True,
        "keyword": keyword,
        "provider_filter": provider_filter or "all",
        "matches_found": len(matches),
        "algorithms": matches,
    }


# ── qgis_get_log_messages ───────────────────────────────────────────


@registry.register(
    name="qgis_get_log_messages",
    description=(
        "Retrieve recent QGIS log messages across all categories (General, "
        "Processing, Plugins, etc.). Use this to debug errors, check "
        "processing outputs, or see system warnings."
    ),
    parameters={
        "type": "object",
        "properties": {
            "max_messages": {
                "type": "integer",
                "description": "Maximum number of recent messages to return (default 50).",
                "default": 50,
            },
            "tag": {
                "type": "string",
                "description": "Optional: filter messages by tag (e.g., 'Processing', 'GAIA').",
            },
        },
    },
)
def _tool_get_log_messages(iface, args: dict[str, Any]) -> dict[str, Any]:
    from qgis.utils import plugins
    
    # Try to find the GaiaAlphaPlugin instance
    plugin_instance = None
    for p in plugins.values():
        if p.__class__.__name__ == "GaiaAlphaPlugin":
            plugin_instance = p
            break
            
    if not plugin_instance:
        return {"ok": False, "error": "GaiaAlphaPlugin instance not found."}
        
    history = plugin_instance.get_log_history()
    
    max_messages = int(args.get("max_messages", 50))
    tag_filter = args.get("tag")
    
    filtered = history
    if tag_filter:
        filtered = [m for m in filtered if m["tag"] == tag_filter]
        
    # Get the latest messages
    result_messages = filtered[-max_messages:]
    
    return {
        "ok": True,
        "count": len(result_messages),
        "messages": result_messages
    }

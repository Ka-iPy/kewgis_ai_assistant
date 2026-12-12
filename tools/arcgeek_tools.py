"""AI tool to run ArcGeek Calculator processing algorithms by name."""

from __future__ import annotations

from typing import Any

from .processing_outputs import processing_result, resolve_inputs
from .registry import registry


# Build the enum list of available algorithm keys at import time.
def _algorithm_keys() -> list[str]:
    from ..arcgeek_provider import ARCGEEK_ALGORITHMS
    return list(ARCGEEK_ALGORITHMS.keys())


def _algorithm_descriptions() -> str:
    """Build a human-friendly list of available algorithms for the tool description."""
    from ..arcgeek_provider import ARCGEEK_ALGORITHMS

    lines = []
    for key, info in ARCGEEK_ALGORITHMS.items():
        lines.append(f"  • {key}: {info['label']}")
    return "\n".join(lines)


@registry.register(
    name="qgis_run_arcgeek_tool",
    description=(
        "Run an ArcGeek Calculator processing algorithm by key name headlessly. "
        "You MUST provide all required parameters in the 'parameters' dict. "
        "If you don't know the parameters, call this tool with ONLY the algorithm "
        "key to receive a detailed list of required and optional parameters.\n\n"
        "Available algorithms:\n"
        "  • coordinate: Calculate Point Coordinates\n"
        "  • line: Calculate Line Geometry\n"
        "  • polygon: Calculate Polygon Geometry\n"
        "  • angles: Calculate Angles\n"
        "  • polygon_to_points: Extract Ordered Points from Polygons\n"
        "  • lines_to_ordered_points: Lines to Ordered Points\n"
        "  • calculate_line: Azimuth and Distance from Coordinates and Table\n"
        "  • export_to_csv: Export to CSV (Excel compatible)\n"
        "  • tree_planting_pattern: Tree Planting Pattern Generator\n"
        "  • watershed_stream: Stream Network with Order\n"
        "  • watershed_basin: Watershed Basin Delineation\n"
        "  • basin_analysis: Watershed Morphometric Analysis\n"
        "  • multiple_basin_delineation: Multiple Basin Delineation by Points\n"
        "  • global_cn: Global Curve Number\n"
        "  • land_use_change: Land Use Change Detection\n"
        "  • weighted_sum: Weighted Sum\n"
        "  • least_cost_path: Least Cost Path Finder\n"
        "  • dam_flood_simulation: Dam Flood Simulation\n"
        "  • kriging_analysis: Kriging Analysis\n"
        "  • contour_export: Export Contours to 3D CAD\n"
        "  • optimized_parcel_division: Optimized Parcel Division\n"
        "  • topographic_profile: Topographic Profile\n"
        "  • satellite_index: Satellite Index Calculator\n"
        "  • enhanced_classification: Enhanced Image Classification\n"
    ),
    parameters={
        "type": "object",
        "properties": {
            "algorithm": {
                "type": "string",
                "description": "Algorithm key (see description for full list).",
            },
            "parameters": {
                "type": "object",
                "description": (
                    "Dict of processing parameters. If omitted, the tool returns "
                    "parameter definitions for the algorithm."
                ),
            },
        },
        "required": ["algorithm"],
    },
)
def _tool_run_arcgeek(iface, args: dict[str, Any]) -> dict[str, Any]:
    from qgis.core import Qgis, QgsProcessingParameterDefinition
    from ..arcgeek_provider import ARCGEEK_ALGORITHMS

    alg_key = str(args.get("algorithm", "")).strip()
    if alg_key not in ARCGEEK_ALGORITHMS:
        available = ", ".join(sorted(ARCGEEK_ALGORITHMS.keys()))
        raise ValueError(
            f"Unknown algorithm key: {alg_key!r}. Available: {available}"
        )

    alg_info = ARCGEEK_ALGORITHMS[alg_key]
    alg_instance = alg_info["class"]()
    alg_instance.initAlgorithm()

    params = args.get("parameters")

    if params:
        # Run headlessly via processing.run()
        from .run_context import run_processing

        try:
            result = run_processing(alg_instance, resolve_inputs(alg_instance, params))
            return dict(processing_result(iface, result), algorithm=alg_key)
        except Exception as e:
            return {"ok": False, "algorithm": alg_key, "error": str(e)}
    else:
        # Return parameter definitions instead of opening a dialog
        flags = getattr(Qgis, "ProcessingParameterFlag", None)
        optional = flags.Optional if flags else QgsProcessingParameterDefinition.FlagOptional
        param_info = []
        try:
            for param in alg_instance.parameterDefinitions():
                param_info.append(
                    {
                        "name": param.name(),
                        "type": param.type(),
                        "description": param.description() or "",
                        "default": str(param.defaultValue()) if param.defaultValue() is not None else None,
                        "optional": bool(param.flags() & optional),
                    }
                )
            return {
                "ok": True,
                "algorithm": alg_key,
                "help": f"Parameters for {alg_info['label']}",
                "parameters": param_info,
            }
        except Exception as e:
            return {"ok": False, "algorithm": alg_key, "error": f"Could not fetch parameters: {str(e)}"}


@registry.register(
    name="qgis_open_arcgeek_dialog",
    description=(
        "Open the QGIS Processing dialog for an ArcGeek Calculator algorithm "
        "with pre-filled parameters. Use this when you want the user to verify "
        "your suggested weights, thresholds, or settings before they run the tool. "
        "The user will see the standard QGIS tool window and can click 'Run' themselves."
    ),
    parameters={
        "type": "object",
        "properties": {
            "algorithm": {
                "type": "string",
                "description": "Algorithm key (e.g. 'watershed_stream', 'weighted_sum').",
            },
            "parameters": {
                "type": "object",
                "description": "Dict of parameters to pre-fill in the dialog.",
            },
        },
        "required": ["algorithm"],
    },
)
def _tool_open_arcgeek_dialog(iface, args: dict[str, Any]) -> dict[str, Any]:
    from ..arcgeek_provider import ARCGEEK_ALGORITHMS
    import processing

    alg_key = str(args.get("algorithm", "")).strip()
    if alg_key not in ARCGEEK_ALGORITHMS:
        raise ValueError(f"Unknown algorithm key: {alg_key!r}")

    alg_info = ARCGEEK_ALGORITHMS[alg_key]
    alg_instance = alg_info["class"]()
    alg_instance.initAlgorithm()
    params = args.get("parameters", {})

    # Open the dialog on the main thread (iface is available)
    if iface is None:
        raise ValueError("iface not available to open dialog")

    # Note: processing.execAlgorithmDialog is the standard way to pop the UI
    processing.execAlgorithmDialog(alg_instance, params)

    return {
        "ok": True,
        "message": f"Opened dialog for {alg_info['label']} with {len(params)} parameters pre-filled.",
    }

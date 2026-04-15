"""AI tool to run ArcGeek Calculator processing algorithms by name."""

from __future__ import annotations

import json
from typing import Any

from .helpers import refresh_canvas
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
        "Run an ArcGeek Calculator processing algorithm by key name. "
        "This opens the QGIS Processing dialog for the chosen algorithm, "
        "or runs it headlessly if parameters are fully specified.\n\n"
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
                    "Optional dict of processing parameters. If omitted, "
                    "the QGIS Processing dialog will open interactively."
                ),
            },
        },
        "required": ["algorithm"],
    },
)
def _tool_run_arcgeek(iface, args: dict[str, Any]) -> dict[str, Any]:
    from ..arcgeek_provider import ARCGEEK_ALGORITHMS

    alg_key = str(args.get("algorithm", "")).strip()
    if alg_key not in ARCGEEK_ALGORITHMS:
        available = ", ".join(sorted(ARCGEEK_ALGORITHMS.keys()))
        raise ValueError(
            f"Unknown algorithm key: {alg_key!r}. Available: {available}"
        )

    alg_info = ARCGEEK_ALGORITHMS[alg_key]
    alg_instance = alg_info["class"]()

    params = args.get("parameters")

    if params:
        # Run headlessly via processing.run()
        import processing

        try:
            result = processing.run(alg_instance, params)
            refresh_canvas(iface)
            # Serialize result for the model (values may be layers/paths)
            safe_result = {}
            for k, v in result.items():
                safe_result[k] = str(v)[:500]
            return {"ok": True, "algorithm": alg_key, "result": safe_result}
        except Exception as e:
            return {"ok": False, "algorithm": alg_key, "error": str(e)}
    else:
        # Open the interactive processing dialog
        from qgis import processing

        try:
            processing.execAlgorithmDialog(alg_instance)
            return {
                "ok": True,
                "algorithm": alg_key,
                "message": f"Opened {alg_info['label']} dialog.",
            }
        except Exception as e:
            return {"ok": False, "algorithm": alg_key, "error": str(e)}

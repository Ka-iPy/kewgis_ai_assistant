"""QGIS Processing Provider that registers all ArcGeek Calculator algorithms."""

from qgis.core import QgsProcessingProvider
from qgis.PyQt.QtGui import QIcon
import os

from .scripts.coordinate_algorithm import CoordinateCalculatorAlgorithm
from .scripts.calculate_line_geometry import CalculateLineGeometryAlgorithm
from .scripts.calculate_polygon_geometry import CalculatePolygonGeometryAlgorithm
from .scripts.from_polygon_to_points import PolygonToPointsAlgorithm
from .scripts.basin_analysis_algorithm import BasinAnalysisAlgorithm
from .scripts.watershed_stream import WatershedAnalysisAlgorithm
from .scripts.lines_to_ordered_points import LinesToOrderedPointsAlgorithm
from .scripts.watershed_basin import WatershedBasinDelineationAlgorithm
from .scripts.calculate_line_algorithm import CalculateLineAlgorithm
from .scripts.land_use_change_algorithm import LandUseChangeDetectionAlgorithm
from .scripts.weighted_sum_tool import WeightedSumTool
from .scripts.optimized_parcel_division import OptimizedParcelDivisionAlgorithm
from .scripts.dam_flood_simulation import DamFloodSimulationAlgorithm
from .scripts.export_to_csv import ExportToCSVAlgorithm
from .scripts.kriging_analysis import KrigingAnalysisAlgorithm
from .scripts.satellite_index_calculator import SatelliteIndexCalculatorAlgorithm
from .scripts.calculate_angles_algorithm import CalculateAnglesAlgorithm
from .scripts.global_cn_calculator import GlobalCNCalculator
from .scripts.contour_export_algorithm import ContourExportAlgorithm
from .scripts.topographic_profile import TopographicProfileAlgorithm
from .scripts.least_cost_path_finder import LeastCostPathFinder
from .scripts.tree_planting_pattern_algorithm import TreePlantingPatternAlgorithm
from .scripts.enhanced_classification_algorithm import EnhancedClassificationAlgorithm
from .scripts.multiple_basin_delineation import MultipleBasinDelineationAlgorithm


class KewGISArcGeekProvider(QgsProcessingProvider):
    """Provides all ArcGeek Calculator algorithms to the QGIS Processing Toolbox."""

    def __init__(self):
        super().__init__()

    def id(self):
        return "kewgis_arcgeek"

    def name(self):
        return "KewGIS ArcGeek Calculator"

    def longName(self):
        return "KewGIS ArcGeek Calculator — Coordinate, Watershed, & Analysis Tools"

    def icon(self):
        icon_path = os.path.join(os.path.dirname(__file__), "icons", "arcgeek", "calculate_xy.png")
        if os.path.isfile(icon_path):
            return QIcon(icon_path)
        return super().icon()

    def loadAlgorithms(self):
        algorithms = [
            CoordinateCalculatorAlgorithm(),
            CalculateLineGeometryAlgorithm(),
            CalculatePolygonGeometryAlgorithm(),
            CalculateAnglesAlgorithm(),
            PolygonToPointsAlgorithm(),
            LinesToOrderedPointsAlgorithm(),
            CalculateLineAlgorithm(),
            ExportToCSVAlgorithm(),
            TreePlantingPatternAlgorithm(),
            WatershedAnalysisAlgorithm(),
            WatershedBasinDelineationAlgorithm(),
            BasinAnalysisAlgorithm(),
            MultipleBasinDelineationAlgorithm(),
            GlobalCNCalculator(),
            LandUseChangeDetectionAlgorithm(),
            WeightedSumTool(),
            LeastCostPathFinder(),
            DamFloodSimulationAlgorithm(),
            KrigingAnalysisAlgorithm(),
            ContourExportAlgorithm(),
            OptimizedParcelDivisionAlgorithm(),
            TopographicProfileAlgorithm(),
            SatelliteIndexCalculatorAlgorithm(),
            EnhancedClassificationAlgorithm(),
        ]
        for alg in algorithms:
            self.addAlgorithm(alg)


# ---------------------------------------------------------------------------
# Algorithm catalog — used by the AI tool and menu builder
# ---------------------------------------------------------------------------

ARCGEEK_ALGORITHMS = {
    # Geometric and Coordinate Tools
    "coordinate": {
        "class": CoordinateCalculatorAlgorithm,
        "label": "Calculate Point Coordinates",
        "icon": "calculate_xy.png",
        "group": "coordinates",
    },
    "line": {
        "class": CalculateLineGeometryAlgorithm,
        "label": "Calculate Line Geometry",
        "icon": "calculate_length.png",
        "group": "coordinates",
    },
    "polygon": {
        "class": CalculatePolygonGeometryAlgorithm,
        "label": "Calculate Polygon Geometry",
        "icon": "calculate_area.png",
        "group": "coordinates",
    },
    "angles": {
        "class": CalculateAnglesAlgorithm,
        "label": "Calculate Angles",
        "icon": "calculate_angles.png",
        "group": "coordinates",
    },
    "polygon_to_points": {
        "class": PolygonToPointsAlgorithm,
        "label": "Extract Ordered Points from Polygons",
        "icon": "order_point.png",
        "group": "coordinates",
    },
    "lines_to_ordered_points": {
        "class": LinesToOrderedPointsAlgorithm,
        "label": "Lines to Ordered Points",
        "icon": "lines_to_points.png",
        "group": "coordinates",
    },
    "calculate_line": {
        "class": CalculateLineAlgorithm,
        "label": "Azimuth and Distance from Coordinates and Table",
        "icon": "calculate_line.png",
        "group": "coordinates",
    },
    "export_to_csv": {
        "class": ExportToCSVAlgorithm,
        "label": "Export to CSV (Excel compatible)",
        "icon": "export_csv.png",
        "group": "coordinates",
    },
    "tree_planting_pattern": {
        "class": TreePlantingPatternAlgorithm,
        "label": "Tree Planting Pattern Generator",
        "icon": "tree_planting.png",
        "group": "coordinates",
    },
    # Hydrological Analysis
    "watershed_stream": {
        "class": WatershedAnalysisAlgorithm,
        "label": "Stream Network with Order",
        "icon": "watershed_network.png",
        "group": "hydrology",
    },
    "watershed_basin": {
        "class": WatershedBasinDelineationAlgorithm,
        "label": "Watershed Basin Delineation",
        "icon": "watershed_basin.png",
        "group": "hydrology",
    },
    "basin_analysis": {
        "class": BasinAnalysisAlgorithm,
        "label": "Watershed Morphometric Analysis",
        "icon": "watershed_morfo.png",
        "group": "hydrology",
    },
    "multiple_basin_delineation": {
        "class": MultipleBasinDelineationAlgorithm,
        "label": "Multiple Basin Delineation by Points",
        "icon": "watershed_basin.png",
        "group": "hydrology",
    },
    "global_cn": {
        "class": GlobalCNCalculator,
        "label": "Global Curve Number",
        "icon": "global_cn.png",
        "group": "hydrology",
    },
    # Land Analysis & Raster
    "land_use_change": {
        "class": LandUseChangeDetectionAlgorithm,
        "label": "Land Use Change Detection",
        "icon": "land_use_change.png",
        "group": "analysis",
    },
    "weighted_sum": {
        "class": WeightedSumTool,
        "label": "Weighted Sum",
        "icon": "weighted_sum.png",
        "group": "analysis",
    },
    "least_cost_path": {
        "class": LeastCostPathFinder,
        "label": "Least Cost Path Finder",
        "icon": "least_cost_path.png",
        "group": "analysis",
    },
    "dam_flood_simulation": {
        "class": DamFloodSimulationAlgorithm,
        "label": "Dam Flood Simulation",
        "icon": "dam_flood.png",
        "group": "analysis",
    },
    "kriging_analysis": {
        "class": KrigingAnalysisAlgorithm,
        "label": "Kriging Analysis",
        "icon": "kriging.png",
        "group": "analysis",
    },
    # 3D/CAD & Terrain
    "contour_export": {
        "class": ContourExportAlgorithm,
        "label": "Export Contours to 3D CAD",
        "icon": "contour_export3DCAD.png",
        "group": "terrain",
    },
    "optimized_parcel_division": {
        "class": OptimizedParcelDivisionAlgorithm,
        "label": "Optimized Parcel Division",
        "icon": "parcel_division.png",
        "group": "terrain",
    },
    # Visualization & Classification
    "topographic_profile": {
        "class": TopographicProfileAlgorithm,
        "label": "Topographic Profile",
        "icon": "topo_profile.png",
        "group": "visualization",
    },
    "satellite_index": {
        "class": SatelliteIndexCalculatorAlgorithm,
        "label": "Satellite Index Calculator",
        "icon": "satellite_index.png",
        "group": "visualization",
    },
    "enhanced_classification": {
        "class": EnhancedClassificationAlgorithm,
        "label": "Enhanced Image Classification",
        "icon": "classification.png",
        "group": "visualization",
    },
}

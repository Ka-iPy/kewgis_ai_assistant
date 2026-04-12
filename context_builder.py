from qgis.core import QgsMapLayer, QgsProject, QgsVectorLayer, QgsWkbTypes
from qgis.utils import iface


def _append_vector_layer_names(parts: list[str]) -> None:
    if iface is None:
        return
    names: list[str] = []
    for _lid, lyr in QgsProject.instance().mapLayers().items():
        if lyr.type() == QgsMapLayer.VectorLayer and isinstance(lyr, QgsVectorLayer):
            names.append(lyr.name())
    if not names:
        return
    names.sort()
    if len(names) > 40:
        parts.append(
            "Vector layers: " + ", ".join(names[:40]) + f" (and {len(names) - 40} more)"
        )
    else:
        parts.append("Vector layers: " + ", ".join(names))


def _summarize_layers(parts: list[str]) -> None:
    project = QgsProject.instance()
    layers = project.mapLayers().values()

    if not layers:
        parts.append("No layers loaded.")
        return

    active = iface.activeLayer() if iface else None

    for layer in layers:
        name = layer.name()
        is_active = layer == active

        # Layer type
        if layer.type() == QgsMapLayer.VectorLayer:
            geom_map = {
                QgsWkbTypes.PointGeometry: "Point",
                QgsWkbTypes.LineGeometry: "Line",
                QgsWkbTypes.PolygonGeometry: "Polygon",
            }
            geom = geom_map.get(layer.geometryType(), "Unknown")
            type_str = f"Vector - {geom}"

            feature_count = layer.featureCount() if layer.isValid() else "?"
            summary = f"{name} ({type_str}, {feature_count} features)"

        elif layer.type() == QgsMapLayer.RasterLayer:
            summary = f"{name} (Raster)"

        else:
            summary = f"{name} (Other)"

        # Selection info
        selected_count = 0
        if isinstance(layer, QgsVectorLayer):
            selected_count = layer.selectedFeatureCount()

        flags = []
        if is_active:
            flags.append("ACTIVE")
        if selected_count > 0:
            flags.append(f"{selected_count} selected")

        flag_str = f" [{' | '.join(flags)}]" if flags else ""

        parts.append(f"Layer: {summary}{flag_str}")


def build_project_context() -> str:
    parts: list[str] = []
    project = QgsProject.instance()
    title = project.title()
    parts.append(f"QGIS project title: {title or '(untitled)'}")

    if iface is None:
        return "\n".join(parts)

    canvas = iface.mapCanvas()
    if canvas is not None:
        crs = canvas.mapSettings().destinationCrs()
        auth = crs.authid() or "(no CRS)"
        parts.append(f"Map CRS (canvas): {auth}")

    _summarize_layers(parts)

    layer = iface.activeLayer()
    if layer is None:
        parts.append("Active layer: none")
        return "\n".join(parts)

    if layer.type() == QgsMapLayer.VectorLayer:
        geom_type = layer.geometryType()
        if geom_type == QgsWkbTypes.PointGeometry:
            geom_str = "Point"
        elif geom_type == QgsWkbTypes.LineGeometry:
            geom_str = "Line"
        elif geom_type == QgsWkbTypes.PolygonGeometry:
            geom_str = "Polygon"
        else:
            geom_str = "Unknown"
        parts.append(f"Active layer: {layer.name()} (Vector - {geom_str})")

        if isinstance(layer, QgsVectorLayer) and layer.isValid():
            parts.append(f"Feature count: {layer.featureCount()}")
            fields = [f.name() for f in layer.fields()]
            if fields:
                parts.append(f"Attribute fields: {', '.join(fields[:40])}")
                if len(fields) > 40:
                    parts.append(f"(and {len(fields) - 40} more fields)")
    elif layer.type() == QgsMapLayer.RasterLayer:
        parts.append(f"Active layer: {layer.name()} (Raster)")
    elif layer.type() == QgsMapLayer.PluginLayer:
        parts.append(f"Active layer: {layer.name()} (Plugin)")
    else:
        parts.append(f"Active layer: {layer.name()} (Unknown)")

    return "\n".join(parts)

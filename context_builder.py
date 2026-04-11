from qgis.core import QgsMapLayerUtils, QgsProject, QgsVectorLayer
from qgis.utils import iface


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
        parts.append(f"Map CRS: {auth}")

    layer = iface.activeLayer()
    if layer is None:
        parts.append("Active layer: none")
        return "\n".join(parts)

    parts.append(f"Active layer name: {layer.name()}")
    parts.append(f"Active layer type: {QgsMapLayerUtils.layerTypeToString(layer.type())}")

    if isinstance(layer, QgsVectorLayer) and layer.isValid():
        parts.append(f"Feature count: {layer.featureCount()}")
        fields = [f.name() for f in layer.fields()]
        if fields:
            parts.append(f"Attribute fields: {', '.join(fields[:40])}")
            if len(fields) > 40:
                parts.append(f"(and {len(fields) - 40} more fields)")

    return "\n".join(parts)

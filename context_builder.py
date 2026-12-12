"""Builds a rich QGIS project context string to include in AI requests."""

from qgis.core import QgsMapLayer, QgsProject, QgsVectorLayer, QgsWkbTypes
from qgis.utils import iface


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _geom_type_str(layer: QgsVectorLayer) -> str:
    geom_map = {
        QgsWkbTypes.PointGeometry: "Point",
        QgsWkbTypes.LineGeometry: "Line",
        QgsWkbTypes.PolygonGeometry: "Polygon",
    }
    return geom_map.get(layer.geometryType(), "Unknown")


def _field_type_str(field) -> str:
    from qgis.PyQt.QtCore import QVariant
    type_map = {
        QVariant.String: "string",
        QVariant.Int: "integer",
        QVariant.Double: "double",
        QVariant.Bool: "boolean",
        QVariant.Date: "date",
        QVariant.DateTime: "datetime",
        QVariant.LongLong: "integer",
        QVariant.UInt: "integer",
        QVariant.ULongLong: "integer",
    }
    return type_map.get(field.type(), "other")


def _layer_visibility(layer) -> bool:
    """Return True if the layer is currently visible in the layer tree."""
    try:
        tree_root = QgsProject.instance().layerTreeRoot()
        if tree_root is None:
            return True
        node = tree_root.findLayer(layer.id())
        return node.isVisible() if node is not None else True
    except Exception:
        return True


def _summarize_layers(parts: list[str], include_fields: bool = True) -> None:
    """Add one line per layer, optionally with field name:type pairs."""
    project = QgsProject.instance()
    layers = list(project.mapLayers().values())

    if not layers:
        parts.append("No layers loaded.")
        return

    active = iface.activeLayer() if iface else None

    for layer in layers:
        name = f"{layer.name()} [id={layer.id()}]"
        is_active = layer == active
        is_visible = _layer_visibility(layer)

        flags: list[str] = []
        if is_active:
            flags.append("ACTIVE")
        if not is_visible:
            flags.append("hidden")

        if layer.type() == QgsMapLayer.VectorLayer and isinstance(layer, QgsVectorLayer):
            geom = _geom_type_str(layer)
            feature_count = layer.featureCount() if layer.isValid() else "?"
            layer_crs = layer.crs().authid() or "?"
            selected_count = layer.selectedFeatureCount()

            if selected_count > 0:
                flags.append(f"{selected_count} selected")

            flag_str = f" [{' | '.join(flags)}]" if flags else ""
            parts.append(
                f"Layer: {name} (Vector/{geom}, {feature_count} features, CRS:{layer_crs}){flag_str}"
            )

            if include_fields and layer.isValid():
                fields = layer.fields()
                field_descs = [
                    f"{f.name()}:{_field_type_str(f)}"
                    for f in fields
                ][:30]
                if field_descs:
                    parts.append(f"  Fields: {', '.join(field_descs)}")
                if len(fields) > 30:
                    parts.append(f"  (and {len(fields) - 30} more fields)")

        elif layer.type() == QgsMapLayer.RasterLayer:
            layer_crs = layer.crs().authid() or "?"
            flag_str = f" [{' | '.join(flags)}]" if flags else ""
            parts.append(f"Layer: {name} (Raster, CRS:{layer_crs}){flag_str}")

        else:
            flag_str = f" [{' | '.join(flags)}]" if flags else ""
            parts.append(f"Layer: {name} (Other){flag_str}")


def _sample_active_layer(parts: list[str], max_rows: int = 3) -> None:
    """Append a few sample attribute rows for the active layer so the model
    can see real values and build correct expressions."""
    if iface is None:
        return
    layer = iface.activeLayer()
    if layer is None or layer.type() != QgsMapLayer.VectorLayer:
        return
    if not isinstance(layer, QgsVectorLayer) or not layer.isValid():
        return

    fields = layer.fields()
    if not fields:
        return

    field_names = [f.name() for f in fields][:20]
    parts.append(f"Sample rows from active layer '{layer.name()}' (up to {max_rows} rows):")
    parts.append(f"  Columns: {', '.join(field_names)}")

    for i, feat in enumerate(layer.getFeatures()):
        if i >= max_rows:
            break
        vals = []
        for fname in field_names:
            v = feat.attribute(fname)
            if v is None:
                vals.append("NULL")
            else:
                s = str(v)
                vals.append(s[:40] if len(s) > 40 else s)
        parts.append(f"  Row {i}: {', '.join(vals)}")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def build_project_context(
    include_fields: bool = True,
    include_samples: bool = False,
) -> str:
    """Build a context string describing the current QGIS project state.

    Parameters
    ----------
    include_fields:
        When True, each vector layer listing includes its field names and types.
        Disable to save tokens with very large projects.
    include_samples:
        When True, append up to 3 sample data rows from the active layer.
        Useful for helping the model build correct attribute expressions.
    """
    parts: list[str] = []
    project = QgsProject.instance()

    title = project.title()
    parts.append(f"QGIS project title: {title or '(untitled)'}")
    parts.append(f"Project CRS: {project.crs().authid() or '(none)'}")

    if iface is None:
        return "\n".join(parts)

    canvas = iface.mapCanvas()
    if canvas is not None:
        crs = canvas.mapSettings().destinationCrs()
        auth = crs.authid() or "(no CRS)"
        parts.append(f"Map canvas CRS: {auth}")
        ext = canvas.extent()
        parts.append(
            f"Canvas extent: xmin={ext.xMinimum():.4f}, ymin={ext.yMinimum():.4f}, "
            f"xmax={ext.xMaximum():.4f}, ymax={ext.yMaximum():.4f}"
        )

    _summarize_layers(parts, include_fields=include_fields)

    if include_samples:
        _sample_active_layer(parts, max_rows=3)

    return "\n".join(parts)

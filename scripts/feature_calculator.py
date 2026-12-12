"""Shared output handling for coordinate, line and polygon calculators."""

from contextlib import nullcontext

from qgis.core import (
    QgsFeature,
    QgsFeatureSink,
    QgsProcessingException,
    QgsGeometry,
    QgsCoordinateTransform,
    QgsDistanceArea,
    QgsUnitTypes,
)

from ..vector_edits import edit_layer, ensure_field, write_value


def calculate(
    algorithm, parameters, context, feedback, source, fields, evaluate, *, update, selected=False
):
    count = source.selectedFeatureCount() if selected else source.featureCount()
    if count == 0:
        raise QgsProcessingException("No selected features" if selected else "Empty input layer")
    if not fields:
        raise QgsProcessingException("Choose at least one output field")
    replace = algorithm.parameterAsBool(parameters, "OVERWRITE_FIELDS", context)
    output_fields = source.fields()
    for field in fields:
        existing = output_fields.lookupField(field.name())
        if existing < 0:
            if not output_fields.append(field):
                raise QgsProcessingException(f"Cannot add {field.name()}")
        elif update and not replace:
            raise QgsProcessingException(
                f"Field {field.name()} already exists. Enable OVERWRITE_FIELDS to replace its values."
            )
        elif (
            output_fields.at(existing).name() != field.name()
            or output_fields.at(existing).type() != field.type()
        ):
            raise QgsProcessingException(f"Incompatible existing field {field.name()}")
    if update:
        target = algorithm.parameterAsVectorLayer(parameters, algorithm.INPUT, context)
        if target is None:
            raise QgsProcessingException("In-place updates need a vector layer")
        dest_id = target.id()
        changes = edit_layer(target, algorithm.displayName(), feedback.isCanceled)
    else:
        sink, dest_id = algorithm.parameterAsSink(
            parameters, algorithm.OUTPUT, context, output_fields, source.wkbType(), source.sourceCrs()
        )
        if sink is None:
            raise QgsProcessingException(algorithm.invalidSinkError(parameters, algorithm.OUTPUT))
        changes = nullcontext()
    processed = 0
    try:
        with changes:
            if update:
                indices = [ensure_field(target, field, reuse=True) for field in fields]
            features = source.getSelectedFeatures() if selected else source.getFeatures()
            for feature in features:
                if feedback.isCanceled():
                    raise QgsProcessingException("Calculation cancelled")
                geom = feature.geometry()
                if geom.isEmpty() or geom.isNull():
                    raise QgsProcessingException(f"Empty geometry on feature {feature.id()}")
                values = evaluate(geom)
                if len(values) != len(fields):
                    raise QgsProcessingException("Unexpected number of output attributes")
                if update:
                    for index, value in zip(indices, values):
                        write_value(target, feature.id(), index, value)
                else:
                    out = QgsFeature(output_fields)
                    out.setGeometry(geom)
                    for i, value in enumerate(feature.attributes()):
                        out[i] = value
                    for field, value in zip(fields, values):
                        out[field.name()] = value
                    if not sink.addFeature(out, QgsFeatureSink.FastInsert):
                        raise QgsProcessingException(f"Failed writing feature {feature.id()}")
                processed += 1
                if count > 0:
                    feedback.setProgress(100.0 * processed / count)
            if feedback.isCanceled():
                raise QgsProcessingException("Calculation cancelled")
            if not processed or (count > 0 and processed != count):
                raise QgsProcessingException(f"Expected {count} features, processed {processed}")
    except ValueError as exc:
        raise QgsProcessingException(str(exc)) from exc
    feedback.pushInfo(f"Calculated values for {processed} features")
    return {algorithm.OUTPUT: dest_id}


def measurements(source, crs, context, ellipsoidal, length_unit, precision, area_unit=None):
    if not source.crs().isValid() or not crs.isValid():
        raise QgsProcessingException("A valid source and measurement CRS are required")
    if not ellipsoidal and crs.isGeographic():
        raise QgsProcessingException("Choose a projected CRS or use ellipsoidal measurements")
    if ellipsoidal:
        meter = QgsDistanceArea()
        meter.setSourceCrs(source.crs(), context.transformContext())
        if not meter.setEllipsoid(crs.ellipsoidAcronym()) or not meter.willUseEllipsoid():
            raise QgsProcessingException("The measurement CRS has no usable ellipsoid")
    else:
        transform = QgsCoordinateTransform(source.crs(), crs, context.transformContext())
        length_factor = QgsUnitTypes.fromUnitToUnitFactor(crs.mapUnits(), length_unit)
        if area_unit is not None:
            area_factor = QgsUnitTypes.fromUnitToUnitFactor(
                QgsUnitTypes.distanceToAreaUnit(crs.mapUnits()), area_unit
            )

    def evaluate(geometry):
        if ellipsoidal:
            if area_unit is not None:
                area = meter.convertAreaMeasurement(meter.measureArea(geometry), area_unit)
                length = meter.measurePerimeter(geometry)
            else:
                length = meter.measureLength(geometry)
            length = meter.convertLengthMeasurement(length, length_unit)
        else:
            projected = QgsGeometry(geometry)
            if source.crs() != crs:
                projected.transform(transform)
            length = projected.length() * length_factor
            if area_unit is not None:
                area = projected.area() * area_factor
        result = [round(length, precision)]
        if area_unit is not None:
            result.insert(0, round(area, precision))
        return result

    return evaluate

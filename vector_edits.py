"""Edit only our own command. Never commit or discard someone else's buffer."""

from __future__ import annotations

from contextlib import contextmanager

from qgis.core import QgsExpression, QgsExpressionContext, QgsExpressionContextUtils


@contextmanager
def edit_layer(layer, label, cancelled=None):
    """Group changes into a single command in the current edit session."""
    if cancelled and cancelled():
        raise ValueError("Cancelled before editing")
    if getattr(layer, "isEditCommandActive", lambda: False)():
        raise ValueError("Finish the active edit command before running Gaia")
    owned = not layer.isEditable()
    if owned and not layer.startEditing():
        raise ValueError(f"Cannot edit {layer.name()!r}")
    active = False
    try:
        layer.beginEditCommand(label)
        active = True
        yield
        if cancelled and cancelled():
            raise ValueError("Cancelled before saving changes")
        layer.endEditCommand()
        active = False
        if owned and not layer.commitChanges():
            errors = " | ".join(layer.commitErrors())
            raise ValueError(errors or "Provider rejected changes")
    except BaseException:
        if active:
            layer.destroyEditCommand()
        if owned and layer.isEditable() and not layer.rollBack():
            raise RuntimeError("Rollback failed. Inspect the layer before retrying.")
        raise


def ensure_field(layer, field, *, reuse=False):
    name = field.name()
    if not name.strip():
        raise ValueError("Field name cannot be empty")
    idx = layer.fields().lookupField(name)
    if idx >= 0:
        original = layer.fields().at(idx)
        if not reuse or original.name() != name or original.type() != field.type():
            raise ValueError(f"Field {name!r} already exists or is incompatible")
        if idx in layer.primaryKeyAttributes():
            raise ValueError(f"Cannot replace primary key {name!r}")
        return idx
    if not layer.addAttribute(field):
        raise ValueError(f"Cannot add field {name!r}")
    idx = layer.fields().indexFromName(name)
    if idx < 0:
        raise ValueError(f"New field {name!r} is unavailable")
    return idx


def write_value(layer, fid, index, value):
    if not layer.changeAttributeValue(fid, index, value):
        raise ValueError(f"Failed writing feature {fid}, column {index}")


def prepare_expression(layer, expression):
    expr = QgsExpression(expression)
    if expr.hasParserError():
        raise ValueError(expr.parserErrorString())
    context = QgsExpressionContext()
    context.appendScopes(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
    context.setFields(layer.fields())
    if not expr.prepare(context):
        raise ValueError(expr.evalErrorString() or "Invalid field expression")
    return expr, context


def matching_ids(layer, expression, cancelled=None):
    expr, context = prepare_expression(layer, expression)
    for feature in layer.getFeatures():
        if cancelled and cancelled():
            raise ValueError("Cancelled during expression evaluation")
        context.setFeature(feature)
        value = expr.evaluate(context)
        if expr.hasEvalError():
            raise ValueError(f"Feature {feature.id()}: {expr.evalErrorString()}")
        if value:
            yield feature.id()


def calculate_field(layer, field, expression, cancelled=None):
    """Validate before changing the schema. An evaluation error aborts this command."""
    expr, context = prepare_expression(layer, expression)
    count = 0
    with edit_layer(layer, f"Gaia: calculate {field.name()}", cancelled):
        index = ensure_field(layer, field)
        for feature in layer.getFeatures():
            if cancelled and cancelled():
                raise ValueError("Cancelled during field calculation")
            context.setFeature(feature)
            value = expr.evaluate(context)
            if expr.hasEvalError():
                raise ValueError(f"Feature {feature.id()}: {expr.evalErrorString()}")
            write_value(layer, feature.id(), index, value)
            count += 1
    layer.triggerRepaint()
    return count

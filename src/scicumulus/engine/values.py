"""Values of relation fields: how they are parsed, and how they are written into activations."""

from __future__ import annotations

import math
from decimal import ROUND_HALF_EVEN, Decimal

from scicumulus.model import FieldType

Value = float | str | None


class FieldValueError(ValueError):
    """A value that does not fit its field."""


def parse_value(text: str, ftype: FieldType, field: str) -> Value:
    """A value read from a dataset or from ERelation.txt; an empty value is NULL."""
    text = text.strip()
    if text == "":
        return None
    if ftype is FieldType.FLOAT:
        try:
            return float(text)
        except ValueError:
            raise FieldValueError(f"field {field} is a float, but the value is {text!r}") from None
    return text


def format_value(value: Value, ftype: FieldType, decimal_places: int | None) -> str:
    """The text that replaces ``%=FIELD%`` and that goes into a ``.hfrag`` file.

    Floats use the field's ``decimalplaces`` with half-even rounding, as the original's
    ``DecimalFormat("###0.00")``. Without ``decimalplaces`` the original rounded to an
    integer; here an integral value is written without decimals (the same text) and any
    other value in full, so nothing is lost.
    """
    if value is None:
        return ""
    if ftype is not FieldType.FLOAT or isinstance(value, str):
        return str(value)
    if math.isnan(value) or math.isinf(value):
        return repr(value)
    if decimal_places is None:
        return str(int(value)) if value.is_integer() else repr(value)
    quantum = Decimal(1).scaleb(-decimal_places)
    return format(Decimal(repr(value)).quantize(quantum, rounding=ROUND_HALF_EVEN), "f")


def replace_tags(text: str, values: dict[str, str], workflow_dir: str, experiment_dir: str) -> str:
    """Replace ``%=FIELD%``, ``%=WFDIR%`` and ``%=EXPDIR%`` as the original's ``processTags``.

    Field tags are upper case. ``%=EXPDIR%`` ends with a slash, as in the original.
    """
    for name, value in values.items():
        text = text.replace(f"%={name.upper()}%", value)
    text = text.replace("%=WFDIR%", workflow_dir)
    return text.replace("%=EXPDIR%", experiment_dir.rstrip("/") + "/")

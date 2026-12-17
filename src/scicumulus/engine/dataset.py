"""Input datasets: ``;``-separated text with a header line, as in the original."""

from __future__ import annotations

from pathlib import Path

from scicumulus.engine.values import FieldValueError, Value, parse_value
from scicumulus.model import FieldDecl, key


class DatasetError(ValueError):
    """A dataset that does not match its relation."""


def read_dataset(path: Path, fields: list[FieldDecl]) -> list[dict[str, Value]]:
    """Read the tuples of an input relation, keyed by lower-case field name.

    Columns are matched to fields by their header names, in any order and letter case
    (the original's ``COPY ... HEADER`` matched them by position). Every field must have a
    column, and every column must be a field.
    """
    try:
        raw = path.read_bytes()
    except OSError as e:
        raise DatasetError(f"cannot read dataset {path}: {e.strerror}") from e
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    lines = [(n, line) for n, line in enumerate(text.splitlines(), start=1) if line.strip()]
    if not lines:
        raise DatasetError(f"dataset {path} is empty: it needs a header line")
    header = [h.strip() for h in lines[0][1].split(";")]
    by_key = {f.key: f for f in fields}
    unknown = [h for h in header if key(h) not in by_key]
    if unknown:
        expected = ", ".join(f.name for f in fields)
        raise DatasetError(
            f"dataset {path} has column(s) {', '.join(unknown)}, which are not fields ({expected})"
        )
    missing = [f.name for f in fields if f.key not in {key(h) for h in header}]
    if missing:
        raise DatasetError(f"dataset {path} has no column for field(s) {', '.join(missing)}")
    if len({key(h) for h in header}) != len(header):
        raise DatasetError(f"dataset {path} repeats a column in its header")

    tuples = []
    for number, line in lines[1:]:
        values = line.split(";")
        if len(values) != len(header):
            raise DatasetError(f"{path}, line {number}: {len(values)} values for {len(header)} columns")
        row: dict[str, Value] = {}
        for name, text_value in zip(header, values, strict=True):
            field = by_key[key(name)]
            try:
                row[field.key] = parse_value(text_value, field.type, field.name)
            except FieldValueError as e:
                raise DatasetError(f"{path}, line {number}: {e}") from None
        tuples.append(row)
    return tuples

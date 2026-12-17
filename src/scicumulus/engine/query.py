"""MR_QUERY and SR_QUERY activities: SQL over the workflow's relations, with no activations.

As in the original, ``%=EWKFID%`` is replaced by the execution's id and ``%=KEY%`` by ``IK``,
and the result becomes the output relation. Result columns are matched to the output fields
by name (``ik`` is required; ``ewkfid``, if selected, is ignored: the execution's id is used).
Unqualified table names refer to the workflow's own relations, and the query cannot write:
the original instead rejected any SQL containing INSERT, DROP or ALTER.
"""

from __future__ import annotations

from scicumulus.engine.planning import InputTuple
from scicumulus.engine.values import Value
from scicumulus.model import Activity, FieldType, WorkflowSpec, key
from scicumulus.provenance.database import Database


class QueryError(RuntimeError):
    """The query of a query activity failed or does not fit its output relation."""


def query_sql(activity: Activity, ewkfid: int) -> str:
    return activity.activation.replace("%=EWKFID%", str(ewkfid)).replace("%=KEY%", "IK")


def run_query(db: Database, spec: WorkflowSpec, activity: Activity, ewkfid: int) -> list[InputTuple]:
    """The output tuples of a query activity, keyed by the ``ik`` they come from."""
    sql = query_sql(activity, ewkfid)
    try:
        columns, rows = db.read_query(spec.schema, sql)
    except Exception as e:
        raise QueryError(f"activity {activity.tag}: {e}") from e
    index = {key(c): i for i, c in enumerate(columns)}
    fields = activity.fields_of(activity.outputs[0])
    missing = [name for name in ["ik", *(f.key for f in fields)] if name not in index]
    if missing:
        raise QueryError(
            f"activity {activity.tag}: the query returns {', '.join(columns) or 'no columns'}, "
            f"but the output relation also needs {', '.join(missing)}"
        )
    result = []
    for row in rows:
        ik = row[index["ik"]]
        if ik is None:
            raise QueryError(f"activity {activity.tag}: the query returned a row without ik")
        values: dict[str, Value] = {}
        for f in fields:
            raw = row[index[f.key]]
            if raw is None:
                values[f.key] = None
            elif f.type is FieldType.FLOAT:
                try:
                    values[f.key] = float(raw)
                except (TypeError, ValueError):
                    raise QueryError(
                        f"activity {activity.tag}: field {f.name} is a float, but the query returned {raw!r}"
                    ) from None
            else:
                values[f.key] = str(raw)
        result.append(InputTuple(int(ik), values))
    return result

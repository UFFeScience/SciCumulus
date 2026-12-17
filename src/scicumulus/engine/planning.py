"""Activation generation (the original's ``generateActivations``) and activation tasks.

MAP, SPLIT_MAP and FILTER produce one activation per input tuple; REDUCE produces one
activation per group of tuples with equal ``operand`` values and writes the group to
``<Relation>.hfrag`` in its workspace. Activations are numbered in ``ik`` order (REDUCE:
in operand order), and activation ``n`` of activity ``act1`` works in ``<expdir>/act1/<n>``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from scicumulus.engine.values import Value, format_value
from scicumulus.model import Activity, FieldType, FileOperation, Operator, WorkflowSpec
from scicumulus.runner.task import ActivationTask, FileField, OutputField

PROGRAM_OPERATORS = (Operator.MAP, Operator.SPLIT_MAP, Operator.FILTER, Operator.REDUCE)


@dataclass(slots=True)
class InputTuple:
    ik: int
    values: dict[str, Value]  # lower-case field name → value


@dataclass(slots=True)
class PlannedActivation:
    number: int
    workspace: Path
    keys: list[int]  # the iks of its input tuples, ascending
    fragment: tuple[str, str] | None = None  # REDUCE: (file name, content)

    @property
    def first_key(self) -> int:
        return self.keys[0]

    @property
    def last_key(self) -> int:
        return self.keys[-1]


def plan_activations(
    activity: Activity, tuples: list[InputTuple], expdir: Path, start: int = 0
) -> list[PlannedActivation]:
    """Activations for ``tuples``, numbered from ``start`` (pipelined MAPs get tuples a few at a time)."""
    if activity.operator not in PROGRAM_OPERATORS:
        raise ValueError(f"{activity.operator} activities run SQL, not activations")
    folder = expdir / activity.tag
    if activity.operator is not Operator.REDUCE:
        ordered = sorted(tuples, key=lambda t: t.ik)
        return [PlannedActivation(n, folder / str(n), [t.ik]) for n, t in enumerate(ordered, start)]
    if start:
        raise ValueError("REDUCE activities are planned at once")

    operands = [o.lower() for o in activity.operands]

    def group_key(t: InputTuple) -> tuple[tuple[bool, Value], ...]:
        # None sorts first; values of one field share a type
        return tuple((t.values.get(o) is not None, t.values.get(o)) for o in operands)

    groups: list[list[InputTuple]] = []
    for t in sorted(tuples, key=lambda t: (group_key(t), t.ik)):
        if groups and group_key(groups[-1][0]) == group_key(t):
            groups[-1].append(t)
        else:
            groups.append([t])
    relation = activity.inputs[0]
    planned = []
    for n, group in enumerate(groups):
        group.sort(key=lambda t: t.ik)
        planned.append(
            PlannedActivation(
                n,
                folder / str(n),
                [t.ik for t in group],
                (f"{relation.name}.hfrag", fragment(activity, [t.values for t in group])),
            )
        )
    return planned


def fragment(activity: Activity, rows: list[dict[str, Value]]) -> str:
    """The ``.hfrag`` file of a REDUCE activation: a header, then one line per tuple."""
    fields = activity.fields_of(activity.inputs[0])
    lines = [";".join(f.name.upper() for f in fields)]
    for row in rows:
        lines.append(";".join(format_value(row.get(f.key), f.type, f.decimal_places) for f in fields))
    return "\n".join(lines) + "\n"


def build_task(
    spec: WorkflowSpec,
    activity: Activity,
    taskid: int,
    workspace: Path,
    first: InputTuple,
    attempt: int = 1,
) -> ActivationTask:
    """The task a worker runs for one activation; ``first`` is its (first) input tuple."""
    input_fields = activity.fields_of(activity.inputs[0])
    output_fields = activity.fields_of(activity.outputs[0])
    values = {
        f.name.upper(): format_value(first.values.get(f.key), f.type, f.decimal_places) for f in input_fields
    }
    files = []
    for f in input_fields:
        if f.type is FieldType.FILE:
            raw = first.values.get(f.key)
            source = None
            if isinstance(raw, str) and raw:
                path = Path(raw)
                source = str(path if path.is_absolute() else spec.expdir / path)
            files.append(
                FileField(f.name.upper(), f.operation or FileOperation.MOVE, bool(f.instrumented), source)
            )
    known = {f.name for f in files}
    for f in output_fields:
        if f.type is FieldType.FILE and f.name.upper() not in known:
            files.append(FileField(f.name.upper(), f.operation or FileOperation.MOVE, bool(f.instrumented)))
    return ActivationTask(
        taskid=taskid,
        activity=activity.tag,
        operator=activity.operator,
        workspace=str(workspace),
        command=activity.activation,
        workflow_dir=str(spec.workflow_dir),
        experiment_dir=str(spec.expdir),
        input_key=first.ik,
        input_values=values,
        output_fields=[OutputField(f.name.upper(), f.type) for f in output_fields],
        template=activity.template,
        extractor=activity.extractor,
        files=files,
        attempt=attempt,
        fail_on_nonzero_exit=spec.execution.fail_on_nonzero_exit,
    )

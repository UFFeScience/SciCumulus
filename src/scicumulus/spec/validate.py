"""Checks that a workflow can run; each failure names the activity, relation or field at fault."""

from __future__ import annotations

import re
from collections.abc import Callable

from scicumulus.model import Activity, RelationType, WorkflowSpec, key
from scicumulus.spec.errors import SpecError

# Relation and field names become unquoted table and column names, as in the original.
IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# Workflow, execution and activity tags become schema names and directory names.
TAG = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
RESERVED_COLUMNS = frozenset({"ewkfid", "ik", "ok"})
# The workflow tag names a database schema; these are taken by SQLite or PostgreSQL.
RESERVED_SCHEMAS = frozenset({"main", "temp", "public", "information_schema", "pg_catalog", "pg_toast"})


def validate(spec: WorkflowSpec, error: Callable[[str], SpecError]) -> None:
    cw, ex = spec.conceptual, spec.execution
    for what, value in (("workflow tag", cw.tag), ("workflow_exectag", ex.exec_tag)):
        if not TAG.match(value):
            raise error(f"{what} {value!r} may only contain letters, digits, '_', '.' and '-'")
    if key(cw.tag) in RESERVED_SCHEMAS:
        raise error(f"workflow tag {cw.tag!r} is reserved by the database; choose another tag")
    if ex.max_failure < 1:
        raise error(f"max_failure must be at least 1, not {ex.max_failure}")
    if ex.reliability is not None and not 0.0 <= ex.reliability <= 1.0:
        raise error(f"reliability must be between 0 and 1, not {ex.reliability}")
    if ex.cores is not None and ex.cores < 1:
        raise error(f"cores must be at least 1, not {ex.cores}")

    tags: set[str] = set()
    relations: dict[str, str] = {}
    for activity in cw.activities:
        if not TAG.match(activity.tag):
            raise error(f"activity tag {activity.tag!r} may only contain letters, digits, '_', '.' and '-'")
        if activity.tag in tags:
            raise error(f"two activities are tagged {activity.tag}")
        tags.add(activity.tag)
        for relation in activity.relations:
            if not IDENTIFIER.match(relation.name):
                raise error(
                    f"activity {activity.tag}: relation name {relation.name!r} is not a valid identifier"
                )
            if relation.key in relations:
                raise error(
                    f"relation {relation.name} is declared by both {relations[relation.key]} "
                    f"and {activity.tag}; each relation is a table and needs its own name"
                )
            relations[relation.key] = activity.tag
        _validate_activity(activity, error)

    _check_acyclic(spec, error)
    for activity in cw.activities:
        for relation in activity.inputs:
            if relation.dependency is None and relation.name not in ex.input_files:
                raise error(
                    f"input relation {relation.name} of activity {activity.tag} has no dataset: add "
                    f'<relation name="{relation.name}" filename="..."/> to <executionWorkflow>'
                )


def _validate_activity(activity: Activity, error: Callable[[str], SpecError]) -> None:
    where = f"activity {activity.tag}"
    inputs, outputs = activity.inputs, activity.outputs
    if not inputs or not outputs:
        raise error(f"{where} needs at least one input and one output relation")
    if not activity.operator.is_query and len(inputs) != 1:
        raise error(f"{where}: {activity.operator} takes exactly one input relation, not {len(inputs)}")

    seen: set[str] = set()
    for f in activity.fields:
        if not IDENTIFIER.match(f.name):
            raise error(f"{where}: field name {f.name!r} is not a valid identifier")
        if f.key in RESERVED_COLUMNS:
            raise error(
                f"{where}: field name {f.name} is reserved (ewkfid, ik and ok are added by SciCumulus)"
            )
        if f.key in seen:
            raise error(f"{where}: field {f.name} is declared twice")
        seen.add(f.key)
        for side, rtype in ((f.input, RelationType.INPUT), (f.output, RelationType.OUTPUT)):
            if side is None:
                continue
            relation = activity.relation(side)
            if relation is None or relation.type is not rtype:
                names = ", ".join(r.name for r in activity.relations if r.type is rtype)
                raise error(
                    f"{where}: field {f.name} says it belongs to {rtype.value.lower()} relation {side}, "
                    f"but the {rtype.value.lower()} relations are: {names}"
                )

    for relation in activity.relations:
        if not activity.fields_of(relation):
            raise error(f"{where}: relation {relation.name} has no fields")

    if activity.operator == "REDUCE":
        if not activity.operands:
            raise error(f'{where}: REDUCE needs operand="<field>[,<field>...]" to group by')
        input_fields = {f.key for f in activity.fields_of(inputs[0])}
        for operand in activity.operands:
            if key(operand) not in input_fields:
                raise error(f"{where}: operand {operand} is not a field of input relation {inputs[0].name}")


def _check_acyclic(spec: WorkflowSpec, error: Callable[[str], SpecError]) -> None:
    deps = {a.tag: a.dependencies for a in spec.conceptual.activities}
    state: dict[str, int] = {}  # 1: visiting, 2: done

    def visit(tag: str, path: list[str]) -> None:
        if state.get(tag) == 2:
            return
        if state.get(tag) == 1:
            cycle = " → ".join([*path[path.index(tag) :], tag])
            raise error(f"the activities depend on each other in a cycle: {cycle}")
        state[tag] = 1
        for dep in deps.get(tag, []):
            visit(dep, [*path, tag])
        state[tag] = 2

    for tag in deps:
        visit(tag, [])

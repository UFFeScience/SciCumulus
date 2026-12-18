"""The workflow editor's side: a workflow as the editor shows it, and back to SciCumulus.xml.

The editor changes the conceptual workflow and the execution settings. Everything else in the file
(environment, database, cloud machines, input files) is kept as it was. A file is saved only if it
reads back without errors, and the previous version is kept beside it as ``SciCumulus.xml.bak``.
"""

from __future__ import annotations

import copy
import os
import re
import tempfile
from pathlib import Path

from scicumulus.model import (
    Activity,
    ConceptualWorkflow,
    ExecModel,
    ExecutionSettings,
    FieldDecl,
    FieldType,
    FileOperation,
    Operator,
    Relation,
    RelationType,
    WorkflowSpec,
)
from scicumulus.spec import SpecError, parse_spec, write_spec
from scicumulus.web import schemas as s

SECRET_ATTRIBUTE = re.compile(
    r"""(\b[\w.-]*(?:password|passwd|secret|access_?key|token)[\w.-]*\s*=\s*)("[^"]*"|'[^']*')""",
    re.IGNORECASE,
)
HIDDEN = "••••••"


def hide_secrets(xml: str) -> str:
    """The file with the values of password-like attributes hidden."""
    return SECRET_ATTRIBUTE.sub(lambda m: f'{m.group(1)}"{HIDDEN}"', xml)


def to_input(spec: WorkflowSpec) -> tuple[s.WorkflowIn | None, str | None]:
    """The workflow as the editor shows it, or why it cannot."""
    activities = []
    for a in spec.conceptual.activities:
        if len(a.inputs) != 1 or len(a.outputs) != 1:
            return None, (
                f"activity {a.tag} has {len(a.inputs)} input and {len(a.outputs)} output relations; "
                "the editor handles one of each, so edit SciCumulus.xml for this workflow"
            )
        source, target = a.inputs[0], a.outputs[0]
        activities.append(
            s.ActivityIn(
                tag=a.tag,
                operator=a.operator.value,
                description=a.description,
                activation=a.activation,
                template=a.template,
                extractor=a.extractor,
                operands=list(a.operands),
                input_relation=source.name,
                output_relation=target.name,
                dependency=source.dependency,
                fields=[
                    s.FieldIn(
                        name=f.name,
                        type=f.type.value,
                        input=f.input is not None and f.input.lower() == source.key,
                        output=f.output is not None and f.output.lower() == target.key,
                        decimal_places=f.decimal_places,
                        operation=f.operation.value if f.operation else None,
                    )
                    for f in a.fields
                ],
            )
        )
    ex = spec.execution
    return (
        s.WorkflowIn(
            tag=spec.conceptual.tag,
            description=spec.conceptual.description,
            exec_tag=ex.exec_tag,
            exec_model=ex.exec_model.value,
            max_failure=ex.max_failure,
            user_interaction=ex.user_interaction,
            redundancy=ex.redundancy,
            reliability=ex.reliability,
            cores=ex.cores,
            input_files=dict(ex.input_files),
            activities=activities,
        ),
        None,
    )


def build_spec(data: s.WorkflowIn, base: WorkflowSpec | None, destination: Path) -> WorkflowSpec:
    """The specification the editor describes, keeping from ``base`` what the editor does not show."""
    activities = []
    for a in data.activities:
        source = Relation(a.input_relation, RelationType.INPUT, a.dependency or None)
        target = Relation(a.output_relation, RelationType.OUTPUT)
        activities.append(
            Activity(
                tag=a.tag,
                operator=Operator(a.operator),
                activation=a.activation,
                description=a.description,
                template=a.template or None,
                extractor=a.extractor or None,
                operands=[o for o in a.operands if o],
                relations=[source, target],
                fields=[
                    FieldDecl(
                        name=f.name,
                        type=FieldType(f.type),
                        input=source.name if f.input else None,
                        output=target.name if f.output else None,
                        decimal_places=f.decimal_places,
                        operation=FileOperation(f.operation) if f.operation else None,
                    )
                    for f in a.fields
                ],
            )
        )
    if base is not None:
        spec = copy.deepcopy(base)
        execution = spec.execution
    else:
        spec = WorkflowSpec(
            conceptual=ConceptualWorkflow(tag=data.tag),
            execution=ExecutionSettings(tag=data.tag, exec_tag=data.exec_tag),
            workflow_dir=destination.parent,
        )
        execution = spec.execution
    spec.conceptual = ConceptualWorkflow(tag=data.tag, description=data.description, activities=activities)
    execution.tag = data.tag
    execution.exec_tag = data.exec_tag
    execution.exec_model = ExecModel(data.exec_model)
    execution.max_failure = data.max_failure
    execution.user_interaction = data.user_interaction
    execution.redundancy = data.redundancy
    execution.reliability = data.reliability
    execution.cores = data.cores
    execution.input_files = dict(data.input_files)
    spec.repairs = []
    return spec


def check(data: s.WorkflowIn, base: WorkflowSpec | None, destination: Path) -> tuple[s.SpecCheck, str | None]:
    """Whether the workflow reads back without errors, the file it makes, and that file unmasked."""
    try:
        xml = write_spec(build_spec(data, base, destination), destination)
    except (ValueError, KeyError) as e:
        return s.SpecCheck(ok=False, errors=[str(e)], xml=""), None
    try:
        parse_spec(xml, source=destination, strict=True)
    except SpecError as e:
        return s.SpecCheck(ok=False, errors=[str(e)], xml=hide_secrets(xml)), None
    return s.SpecCheck(ok=True, errors=[], xml=hide_secrets(xml)), xml


def save(destination: Path, xml: str) -> None:
    """Replace the file in one step, keeping the previous version as ``<name>.bak``."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        backup = destination.with_name(destination.name + ".bak")
        backup.write_bytes(destination.read_bytes())
    handle, temporary = tempfile.mkstemp(dir=destination.parent, prefix=".SciCumulus.", suffix=".xml")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(xml)
        os.replace(temporary, destination)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise

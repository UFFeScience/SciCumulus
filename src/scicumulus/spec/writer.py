"""Write a :class:`~scicumulus.model.WorkflowSpec` back to the SciCumulus.xml format.

The output is the original format without its faults, so ``read(write(spec))`` gives the
same workflow. ``workflow_dir`` is written relative to the destination file when one is given.
"""

from __future__ import annotations

import os
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement, indent, tostring

from scicumulus.model import WorkflowSpec


def write_spec(spec: WorkflowSpec, destination: Path | None = None) -> str:
    root = Element("SciCumulus")
    ex = spec.execution

    env = SubElement(root, "environment", type=spec.environment)
    if spec.cloud and spec.cloud.cluster_name:
        env.set("cluster_name", spec.cloud.cluster_name)

    constraint = SubElement(root, "constraint", workflow_exectag=ex.exec_tag)
    if ex.cores is not None:
        constraint.set("cores", str(ex.cores))
    if spec.cloud:
        for name, value in spec.cloud.limits.items():
            constraint.set(name, _num(value))

    workspace = SubElement(root, "workspace", workflow_dir=_dir(spec.workflow_dir, destination))
    if spec.cloud and spec.cloud.bucket_name:
        workspace.set("bucket_name", spec.cloud.bucket_name)

    if spec.database is not None:
        db = SubElement(root, "database")
        for name in ("name", "username", "password", "port", "server"):
            value = getattr(spec.database, name)
            if value is not None:
                db.set(name, str(value))

    if spec.cloud and (spec.cloud.vm_types or spec.cloud.image or spec.cloud.user):
        machines = SubElement(root, "machineTypes")
        if spec.cloud.image:
            machines.set("image", spec.cloud.image)
        if spec.cloud.user:
            machines.set("user", spec.cloud.user)
        for vm in spec.cloud.vm_types:
            SubElement(
                machines,
                "vm",
                type=vm.type,
                financial_cost=_num(vm.financial_cost),
                disk_space=_num(vm.disk_space),
                ram=str(vm.ram),
                gflops=_num(vm.gflops),
                platform=vm.platform,
                cores=str(vm.cores),
            )

    cw = SubElement(
        root, "conceptualWorkflow", {"tag": spec.conceptual.tag, "description": spec.conceptual.description}
    )
    for activity in spec.conceptual.activities:
        act = SubElement(
            cw,
            "activity",
            {"tag": activity.tag, "description": activity.description, "type": activity.operator.value},
        )
        if activity.template is not None:
            act.set("template", activity.template)
        act.set("activation", activity.activation)
        if activity.extractor is not None:
            act.set("extractor", activity.extractor)
        if activity.operands:
            act.set("operand", ",".join(activity.operands))
        for relation in activity.relations:
            rel = SubElement(act, "relation", reltype=relation.type.value.capitalize(), name=relation.name)
            if relation.dependency is not None:
                rel.set("dependency", relation.dependency)
        for f in activity.fields:
            fe = SubElement(act, "field", name=f.name, type=f.type.value)
            if f.input is not None:
                fe.set("input", f.input)
            if f.output is not None:
                fe.set("output", f.output)
            if f.decimal_places is not None:
                fe.set("decimalplaces", str(f.decimal_places))
            if f.operation is not None:
                fe.set("operation", f.operation.value)
            if f.instrumented is not None:
                fe.set("instrumented", _bool(f.instrumented))

    ew = SubElement(
        root,
        "executionWorkflow",
        {
            "tag": ex.tag,
            "execmodel": ex.exec_model.value,
            "expdir": ex.expdir,
            "max_failure": str(ex.max_failure),
            "user_interaction": _bool(ex.user_interaction),
            "redundancy": _bool(ex.redundancy),
        },
    )
    if ex.reliability is not None:
        ew.set("reliability", _num(ex.reliability))
    if ex.fail_on_nonzero_exit:
        ew.set("fail_on_nonzero_exit", "true")
    if ex.verbose:
        ew.set("verbose", "true")
    for name, filename in ex.input_files.items():
        SubElement(ew, "relation", name=name, filename=filename)

    indent(root, space="\t")
    return tostring(root, encoding="unicode", xml_declaration=True) + "\n"


def _dir(path: Path, destination: Path | None) -> str:
    if destination is None:
        return str(path)
    rel = os.path.relpath(path, Path(destination).resolve().parent)
    return Path(rel).as_posix()


def _bool(value: bool) -> str:
    return "true" if value else "false"


def _num(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(value)

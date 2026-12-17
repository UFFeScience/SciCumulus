"""Read a SciCumulus.xml file into a :class:`~scicumulus.model.WorkflowSpec`.

The reader accepts the original format unchanged. Faults that the original files are
known to have are repaired and recorded in ``spec.repairs`` (see ``docs/MIGRATION.md``);
with ``strict=True`` each of them is an error instead.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring

from scicumulus.model import (
    UNSUPPORTED_OPERATORS,
    Activity,
    CloudSettings,
    ConceptualWorkflow,
    DatabaseSettings,
    ExecModel,
    ExecutionSettings,
    FieldDecl,
    FieldType,
    FileOperation,
    Operator,
    Relation,
    RelationType,
    Repair,
    VmType,
    WorkflowSpec,
    key,
)
from scicumulus.spec.errors import SpecError
from scicumulus.spec.validate import validate

# |#workflow directory#|, |#database name#|, ... : values the user was meant to fill in
PLACEHOLDER = re.compile(r"\|#[^|]*#\|")
# workflow_dir="...""  : a stray quote after an attribute value (examples 1-5)
STRAY_QUOTE = re.compile(r'="([^"]*)""(?=[\s/>])')

CONSTRAINT_LIMITS = (
    "max_time",
    "max_financial_cost",
    "max_vm_amount",
    "total_ram",
    "total_disk",
    "alfa1",
    "alfa2",
    "alfa3",
)


def read_spec(
    path: str | os.PathLike[str], *, strict: bool = False, workflow_dir: Path | None = None
) -> WorkflowSpec:
    """Read and validate a workflow file. ``workflow_dir`` overrides ``<workspace workflow_dir>``."""
    source = Path(path).resolve()
    try:
        data = source.read_bytes()
    except OSError as e:
        raise SpecError(f"cannot read {source}: {e.strerror}") from e
    return parse_spec(data, source=source, strict=strict, workflow_dir=workflow_dir)


def parse_spec(
    data: bytes | str,
    *,
    source: Path | None = None,
    strict: bool = False,
    workflow_dir: Path | None = None,
) -> WorkflowSpec:
    return _Reader(source, strict).read(data, workflow_dir)


class _Reader:
    def __init__(self, source: Path | None, strict: bool) -> None:
        self.source = source
        self.strict = strict
        self.repairs: list[Repair] = []
        self.where = str(source) if source else "<workflow>"

    # -- recording -------------------------------------------------------------------------
    def repair(self, code: str, message: str) -> None:
        """A fault of a legacy file that is fixed here; an error in strict mode."""
        if self.strict:
            raise SpecError(f"{self.where}: {message} (strict mode: not repaired)")
        self.repairs.append(Repair(code, message))

    def note(self, code: str, message: str) -> None:
        """A default applied or a legacy setting ignored; never an error."""
        self.repairs.append(Repair(code, message))

    def error(self, message: str) -> SpecError:
        return SpecError(f"{self.where}: {message}")

    # -- parsing ---------------------------------------------------------------------------
    def read(self, data: bytes | str, workflow_dir: Path | None) -> WorkflowSpec:
        root = self.parse_xml(data)
        if root.tag != "SciCumulus":
            raise self.error(f"the root element is <{root.tag}>, expected <SciCumulus>")

        environment, verbose, cluster_name = self.read_environment(root)
        conceptual = self.read_conceptual(root)
        self.repair_dependent_inputs(conceptual)
        execution = self.read_execution(root, conceptual)
        execution.verbose = execution.verbose or verbose
        cloud = self.read_cloud(root, cluster_name)
        spec = WorkflowSpec(
            conceptual=conceptual,
            execution=execution,
            workflow_dir=self.read_workflow_dir(root, workflow_dir),
            environment=environment,
            database=self.read_database(root),
            cloud=cloud,
            source=self.source,
        )
        self.repair_dataset_names(spec)
        spec.repairs = self.repairs
        validate(spec, self.error)
        return spec

    def parse_xml(self, data: bytes | str) -> Element:
        try:
            return _fromstring(data)
        except DefusedXmlException as e:
            raise self.error(f"forbidden XML construct: {e}") from e
        except ParseError as first:
            text = data.decode("utf-8", errors="replace") if isinstance(data, bytes) else data
            fixed, count = STRAY_QUOTE.subn(r'="\1"', text)
            if count == 0:
                raise self.error(f"not well-formed XML: {first}") from first
            self.repair("stray-quote", f"removed {count} stray quote(s) after an attribute value")
            try:
                return _fromstring(fixed)
            except ParseError:
                raise self.error(f"not well-formed XML: {first}") from first

    def read_environment(self, root: Element) -> tuple[str, bool, str | None]:
        env = root.find("environment")
        if env is None:
            return "LOCAL", False, None
        return (
            (_attr(env, "type") or "LOCAL").upper(),
            _bool(env, "verbose"),
            _attr(env, "cluster_name"),
        )

    def read_workflow_dir(self, root: Element, override: Path | None) -> Path:
        base = self.source.parent if self.source else Path.cwd()
        if override is not None:
            return Path(override).resolve()
        ws = root.find("workspace")
        raw = _attr(ws, "workflow_dir") if ws is not None else None
        if raw is None:
            self.note("default-workflow-dir", f"no workflow_dir: using {base}")
            return base
        if PLACEHOLDER.search(raw):
            self.repair("placeholder-workflow-dir", f"workflow_dir {raw!r} is a placeholder: using {base}")
            return base
        path = Path(raw)
        if not path.is_absolute():
            return (base / path).resolve()
        if not path.exists() and self.source is not None:
            self.repair("missing-workflow-dir", f"workflow_dir {raw} does not exist: using {base}")
            return base
        return path

    def read_database(self, root: Element) -> DatabaseSettings | None:
        db = root.find("database")
        if db is None:
            return None
        values = {a: _attr(db, a) for a in ("name", "username", "password", "port", "server")}
        if any(v is not None and PLACEHOLDER.search(v) for v in values.values()):
            self.repair("placeholder-database", "the <database> element holds placeholders: ignored")
            return None
        port = values["port"]
        return DatabaseSettings(
            name=values["name"],
            username=values["username"],
            password=values["password"],
            port=self.integer(port, "database port") if port is not None else None,
            server=values["server"],
        )

    def read_cloud(self, root: Element, cluster_name: str | None) -> CloudSettings | None:
        for name, what in (
            ("credentials", "the aws provider uses the standard AWS credential chain"),
            ("binary", "SciCumulus is no longer started from jar files"),
            ("query", "SCQP is not ported"),
        ):
            if root.find(name) is not None:
                self.note(f"ignored-{name}", f"the <{name}> element is ignored: {what}")

        constraint = root.find("constraint")
        limits = {}
        if constraint is not None:
            for name in CONSTRAINT_LIMITS:
                value = _attr(constraint, name)
                if value is not None:
                    limits[name] = self.number(value, f"constraint {name}")
        machines = root.find("machineTypes")
        if machines is None:
            machines = root.find("machine")
        vm_types = []
        image = user = None
        if machines is not None:
            image, user = _attr(machines, "image"), _attr(machines, "user")
            if _attr(machines, "password") is not None:
                self.note("ignored-machine-password", "the machine password is ignored: use SSH keys")
            for vm in root.iter("vm"):
                vm_types.append(
                    VmType(
                        type=_attr(vm, "type") or "",
                        cores=self.integer(_attr(vm, "cores"), "vm cores"),
                        ram=self.integer(_attr(vm, "ram"), "vm ram"),
                        gflops=self.number(_attr(vm, "gflops"), "vm gflops"),
                        disk_space=self.number(_attr(vm, "disk_space"), "vm disk_space"),
                        financial_cost=self.number(_attr(vm, "financial_cost"), "vm financial_cost"),
                        platform=_attr(vm, "platform") or "",
                    )
                )
        ws = root.find("workspace")
        bucket = _attr(ws, "bucket_name") if ws is not None else None
        if not (cluster_name or limits or vm_types or image or user or bucket):
            return None
        return CloudSettings(cluster_name, limits, vm_types, image, user, bucket)

    def read_conceptual(self, root: Element) -> ConceptualWorkflow:
        cw = root.find("conceptualWorkflow")
        if cw is None:
            raise self.error("there is no <conceptualWorkflow>")
        tag = _attr(cw, "tag")
        if not tag:
            raise self.error("<conceptualWorkflow> has no tag")
        workflow = ConceptualWorkflow(tag=tag, description=_attr(cw, "description") or "")
        for element in cw:
            if element.tag != "activity":
                raise self.error(f"unexpected <{element.tag}> in <conceptualWorkflow>")
            workflow.activities.append(self.read_activity(element))
        if not workflow.activities:
            raise self.error("the workflow has no activities")
        return workflow

    def read_activity(self, element: Element) -> Activity:
        tag = _attr(element, "tag")
        if not tag:
            raise self.error("an <activity> has no tag")
        where = f"activity {tag}"
        op_name = (_attr(element, "type") or "").upper()
        if op_name in UNSUPPORTED_OPERATORS:
            raise self.error(
                f"{where}: operator {op_name} is not supported (the original never implemented it)"
            )
        try:
            operator = Operator(op_name)
        except ValueError:
            valid = ", ".join(o.value for o in Operator)
            raise self.error(f"{where}: unknown type {op_name!r}; expected one of {valid}") from None
        activation = _attr(element, "activation")
        if not activation:
            raise self.error(f"{where}: no activation")
        template = _attr(element, "template")
        if template is not None and PLACEHOLDER.search(template):
            self.repair("placeholder-template", f"{where}: template {template!r} is a placeholder: ignored")
            template = None
        operand = _attr(element, "operand")
        activity = Activity(
            tag=tag,
            operator=operator,
            activation=activation,
            description=_attr(element, "description") or "",
            template=template,
            extractor=_attr(element, "extractor"),
            operands=[o.strip() for o in operand.split(",") if o.strip()] if operand else [],
        )
        for child in element:
            if child.tag == "relation":
                activity.relations.append(self.read_relation(child, where))
            elif child.tag == "field":
                activity.fields.append(self.read_field(child, where))
            else:
                raise self.error(f"{where}: unexpected <{child.tag}>")
        return activity

    def read_relation(self, element: Element, where: str) -> Relation:
        reltype = (_attr(element, "reltype") or "").upper()
        try:
            rtype = RelationType(reltype)
        except ValueError:
            raise self.error(f"{where}: relation reltype must be Input or Output, not {reltype!r}") from None
        return Relation(
            name=_attr(element, "name") or "", type=rtype, dependency=_attr(element, "dependency")
        )

    def read_field(self, element: Element, where: str) -> FieldDecl:
        name = _attr(element, "name")
        if not name:
            raise self.error(f"{where}: a <field> has no name")
        ftype = (_attr(element, "type") or "").lower()
        try:
            field_type = FieldType(ftype)
        except ValueError:
            raise self.error(
                f"{where}: field {name} has type {ftype!r}; expected float, string or file"
            ) from None
        places = _attr(element, "decimalplaces")
        operation = _attr(element, "operation")
        try:
            file_op = FileOperation(operation.upper()) if operation else None
        except ValueError:
            valid = ", ".join(o.value for o in FileOperation)
            raise self.error(f"{where}: field {name} has operation {operation!r}; expected {valid}") from None
        instrumented = _attr(element, "instrumented")
        return FieldDecl(
            name=name,
            type=field_type,
            input=_attr(element, "input"),
            output=_attr(element, "output"),
            decimal_places=self.integer(places, f"{where} field {name} decimalplaces") if places else None,
            operation=file_op,
            instrumented=None if instrumented is None else instrumented.lower() in ("true", "t"),
        )

    def repair_dependent_inputs(self, workflow: ConceptualWorkflow) -> None:
        """Name unnamed dependent input relations and give them their upstream fields.

        Examples 1-5 declare ``<relation reltype="Input" dependency="act1"/>`` with no name
        and no fields (the original Setup failed on it). The data of a dependent input
        relation is the upstream output relation (``ok AS ik``), so it gets that relation's
        fields; its name follows the activity's output relation (``OMod1Act2`` → ``IMod1Act2``).
        """
        taken = {r.key for a in workflow.activities for r in a.relations if r.name}
        for activity in workflow.activities:
            for relation in activity.inputs:
                if relation.dependency is None:
                    if not relation.name:
                        raise self.error(
                            f"activity {activity.tag}: an input relation needs a name or a dependency"
                        )
                    continue
                upstream = self.find_activity(workflow, relation.dependency, activity.tag)
                outputs = upstream.outputs
                if len(outputs) != 1:
                    raise self.error(
                        f"activity {activity.tag} depends on {upstream.tag}, which must have exactly one "
                        f"output relation (it has {len(outputs)})"
                    )
                relation.dependency = upstream.tag
                unnamed = not relation.name
                if unnamed:
                    relation.name = _input_name(activity, taken)
                    taken.add(relation.key)
                if unnamed or not activity.fields_of(relation):
                    inherited = _inherit_fields(activity, relation, upstream, outputs[0])
                    names = ", ".join(inherited) or "none"
                    if unnamed:
                        message = (
                            f"activity {activity.tag}: the input relation fed by {upstream.tag} had no name; "
                            f"named it {relation.name} with the fields of {outputs[0].name} ({names})"
                        )
                        self.repair("unnamed-dependent-input", message)
                    else:
                        message = (
                            f"activity {activity.tag}: input relation {relation.name} declares no fields; "
                            f"using those of {outputs[0].name} ({names})"
                        )
                        self.repair("dependent-input-fields", message)

    def find_activity(self, workflow: ConceptualWorkflow, tag: str, by: str) -> Activity:
        found = workflow.activity(tag) or next(
            (a for a in workflow.activities if key(a.tag) == key(tag)), None
        )
        if found is None:
            raise self.error(f"activity {by} depends on {tag!r}, which is not an activity of the workflow")
        return found

    def read_execution(self, root: Element, conceptual: ConceptualWorkflow) -> ExecutionSettings:
        ew = root.find("executionWorkflow")
        if ew is None:
            raise self.error("there is no <executionWorkflow>")
        tag = _attr(ew, "tag") or conceptual.tag
        if key(tag) != key(conceptual.tag):
            raise self.error(
                f"<executionWorkflow tag={tag!r}> does not match <conceptualWorkflow tag={conceptual.tag!r}>"
            )
        constraint = root.find("constraint")
        exec_tag = _attr(constraint, "workflow_exectag") if constraint is not None else None
        if not exec_tag:
            self.note("default-exectag", f"no workflow_exectag: using the workflow tag {conceptual.tag}")
            exec_tag = conceptual.tag
        cores_attr = _attr(constraint, "cores") if constraint is not None else None
        model_name = (_attr(ew, "execmodel") or "DYN_FAF").upper()
        try:
            exec_model = ExecModel(model_name)
        except ValueError:
            valid = ", ".join(m.value for m in ExecModel)
            raise self.error(f"execmodel {model_name!r} is not one of {valid}") from None
        expdir = _attr(ew, "expdir")
        if expdir is None:
            self.note("default-expdir", "no expdir: using %=WFDIR%/exp")
            expdir = "%=WFDIR%/exp"
        max_failure_attr = _attr(ew, "max_failure")
        if max_failure_attr is None:
            self.note("default-max-failure", "no max_failure: each activation runs at most once")
            max_failure = 1
        else:
            max_failure = self.integer(max_failure_attr, "max_failure")
        reliability_attr = _attr(ew, "reliability")
        settings = ExecutionSettings(
            tag=tag,
            exec_tag=exec_tag,
            exec_model=exec_model,
            expdir=expdir,
            max_failure=max_failure,
            user_interaction=_bool(ew, "user_interaction"),
            redundancy=_bool(ew, "redundancy"),
            reliability=self.number(reliability_attr, "reliability")
            if reliability_attr is not None
            else None,
            fail_on_nonzero_exit=_bool(ew, "fail_on_nonzero_exit"),
            verbose=_bool(ew, "verbose"),
            cores=self.integer(cores_attr, "cores") if cores_attr is not None else None,
        )
        declared = {r.key: r for a in conceptual.activities for r in a.inputs if r.dependency is None}
        for element in ew.iter("relation"):
            name = _attr(element, "name") or ""
            relation = declared.get(key(name))
            if relation is None:
                possible = ", ".join(r.name for r in declared.values())
                raise self.error(
                    f"the input relation {name!r} of <executionWorkflow> is not an input relation of the "
                    f"workflow; possible input relations are: {possible}"
                )
            filename = _attr(element, "filename")
            if not filename:
                raise self.error(f"input relation {name} has no filename")
            settings.input_files[relation.name] = filename
        return settings

    def repair_dataset_names(self, spec: WorkflowSpec) -> None:
        """``input.dataset`` naming ``Input.dataset`` works only on case-insensitive disks."""
        try:
            present = os.listdir(spec.expdir)
        except OSError:
            return
        for relation, filename in list(spec.execution.input_files.items()):
            if "/" in filename or filename in present:
                continue
            matches = [p for p in present if p.lower() == filename.lower()]
            if len(matches) == 1:
                self.repair(
                    "dataset-name-case",
                    f"dataset {filename} of {relation} is named {matches[0]} on disk: using {matches[0]}",
                )
                spec.execution.input_files[relation] = matches[0]

    # -- values ----------------------------------------------------------------------------
    def integer(self, value: str | None, what: str) -> int:
        try:
            return int(value or "")
        except ValueError:
            raise self.error(f"{what} must be an integer, not {value!r}") from None

    def number(self, value: str | None, what: str) -> float:
        try:
            return float(value or "")
        except ValueError:
            raise self.error(f"{what} must be a number, not {value!r}") from None


def _fromstring(data: bytes | str) -> Element:
    return fromstring(data, forbid_dtd=True)


def _attr(element: Element, name: str) -> str | None:
    """An attribute's value; empty values count as absent, as the original's ``getAttribute`` did."""
    value = element.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _bool(element: Element, name: str) -> bool:
    return (_attr(element, name) or "").lower() == "true"


def _input_name(activity: Activity, taken: set[str]) -> str:
    outputs = activity.outputs
    base = None
    if len(outputs) == 1 and outputs[0].name[:1] in ("O", "o") and len(outputs[0].name) > 1:
        base = "I" + outputs[0].name[1:]
    if base is None or key(base) in taken:
        base = f"I{activity.tag}"
    name, n = base, 2
    while key(name) in taken:
        name, n = f"{base}{n}", n + 1
    return name


def _inherit_fields(
    activity: Activity, relation: Relation, upstream: Activity, upstream_output: Relation
) -> list[str]:
    names = []
    for up in upstream.fields_of(upstream_output):
        own = next((f for f in activity.fields if f.key == up.key), None)
        if own is None:
            activity.fields.append(
                FieldDecl(name=up.name, type=up.type, input=relation.name, decimal_places=up.decimal_places)
            )
        elif own.input is None:
            own.input = relation.name
        else:
            continue
        names.append(up.name)
    return names

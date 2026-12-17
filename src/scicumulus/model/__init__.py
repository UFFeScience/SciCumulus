"""The workflow model: what a SciCumulus.xml file describes.

Names are kept as written in the file (``IMod1Act1``). The original lower-cased
relation, field and workflow names when it stored them, so comparisons and database
identifiers use :func:`key`, the lower-cased form.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path


def key(name: str) -> str:
    """The case-insensitive identity of a name, as the original database stored it."""
    return name.lower()


class Operator(StrEnum):
    MAP = "MAP"
    SPLIT_MAP = "SPLIT_MAP"
    REDUCE = "REDUCE"
    FILTER = "FILTER"
    SR_QUERY = "SR_QUERY"
    MR_QUERY = "MR_QUERY"

    @property
    def is_query(self) -> bool:
        """Query activities run SQL in the database instead of programs."""
        return self in (Operator.SR_QUERY, Operator.MR_QUERY)


# Operators the original declared but never implemented.
UNSUPPORTED_OPERATORS = frozenset({"SLICED_MAP", "EVALUATE"})


class RelationType(StrEnum):
    INPUT = "INPUT"
    OUTPUT = "OUTPUT"


class FieldType(StrEnum):
    FLOAT = "float"
    STRING = "string"
    FILE = "file"


class FileOperation(StrEnum):
    MOVE = "MOVE"
    MOVE_DELETE = "MOVE_DELETE"
    COPY = "COPY"
    COPY_DELETE = "COPY_DELETE"


class ExecModel(StrEnum):
    STA_FAF = "STA_FAF"
    DYN_FAF = "DYN_FAF"
    STA_FTF = "STA_FTF"
    DYN_FTF = "DYN_FTF"

    @property
    def is_dynamic(self) -> bool:
        return self.name.startswith("DYN")

    @property
    def is_pipelined(self) -> bool:
        """FTF (first tuple first) pipelines MAP → MAP; FAF (first activity first) does not."""
        return self.name.endswith("FTF")


class Status(StrEnum):
    """Status of an activity or an activation (``eactivity.status``, ``eactivation.status``)."""

    BLOCKED = "BLOCKED"
    READY = "READY"
    RUNNING = "RUNNING"
    PIPELINED = "PIPELINED"
    FINISHED = "FINISHED"
    FINISHED_WITH_ERROR = "FINISHED_WITH_ERROR"
    ABORT = "ABORT"

    @property
    def is_final(self) -> bool:
        return self in (Status.FINISHED, Status.FINISHED_WITH_ERROR, Status.ABORT)


@dataclass(slots=True)
class FieldDecl:
    """A ``<field>`` of an activity; it belongs to an input relation, an output relation or both."""

    name: str
    type: FieldType
    input: str | None = None
    output: str | None = None
    decimal_places: int | None = None
    operation: FileOperation | None = None
    instrumented: bool | None = None

    @property
    def key(self) -> str:
        return key(self.name)


@dataclass(slots=True)
class Relation:
    """A ``<relation>`` of an activity. A dependent input relation is fed by another activity's output."""

    name: str
    type: RelationType
    dependency: str | None = None

    @property
    def key(self) -> str:
        return key(self.name)


@dataclass(slots=True)
class Activity:
    tag: str
    operator: Operator
    activation: str
    description: str = ""
    template: str | None = None
    extractor: str | None = None
    operands: list[str] = field(default_factory=list)
    relations: list[Relation] = field(default_factory=list)
    fields: list[FieldDecl] = field(default_factory=list)

    @property
    def inputs(self) -> list[Relation]:
        return [r for r in self.relations if r.type is RelationType.INPUT]

    @property
    def outputs(self) -> list[Relation]:
        return [r for r in self.relations if r.type is RelationType.OUTPUT]

    @property
    def dependencies(self) -> list[str]:
        """Tags of the activities whose output this activity consumes."""
        return [r.dependency for r in self.inputs if r.dependency is not None]

    def relation(self, name: str) -> Relation | None:
        for r in self.relations:
            if r.key == key(name):
                return r
        return None

    def fields_of(self, relation: Relation | str) -> list[FieldDecl]:
        """The fields of one of this activity's relations, in declaration order."""
        rkey = key(relation if isinstance(relation, str) else relation.name)
        return [
            f
            for f in self.fields
            if (f.input is not None and key(f.input) == rkey)
            or (f.output is not None and key(f.output) == rkey)
        ]


@dataclass(slots=True)
class ConceptualWorkflow:
    tag: str
    description: str = ""
    activities: list[Activity] = field(default_factory=list)

    def activity(self, tag: str) -> Activity | None:
        for a in self.activities:
            if a.tag == tag:
                return a
        return None


@dataclass(slots=True)
class ExecutionSettings:
    """``<executionWorkflow>`` plus the ``workflow_exectag`` and ``cores`` of ``<constraint>``."""

    tag: str
    exec_tag: str
    exec_model: ExecModel = ExecModel.DYN_FAF
    expdir: str = "%=WFDIR%/exp"
    # relation name → dataset file name, for the input relations that are not fed by an activity
    input_files: dict[str, str] = field(default_factory=dict)
    max_failure: int = 1
    user_interaction: bool = False
    redundancy: bool = False
    # None: the reliability check is off
    reliability: float | None = None
    # New: by default (as in the original) a non-zero exit code alone is not a failure.
    fail_on_nonzero_exit: bool = False
    verbose: bool = False
    cores: int | None = None


@dataclass(slots=True)
class DatabaseSettings:
    name: str | None = None
    username: str | None = None
    password: str | None = None
    port: int | None = None
    server: str | None = None

    def __repr__(self) -> str:  # never show the password
        return (
            f"DatabaseSettings(name={self.name!r}, username={self.username!r}, password=***, "
            f"port={self.port!r}, server={self.server!r})"
        )


@dataclass(slots=True)
class VmType:
    type: str
    cores: int
    ram: int
    gflops: float
    disk_space: float
    financial_cost: float
    platform: str = ""


@dataclass(slots=True)
class CloudSettings:
    """Cloud-related settings of the original format, kept for the cloud providers and VM sizing."""

    cluster_name: str | None = None
    limits: dict[str, float] = field(default_factory=dict)  # max_time, max_financial_cost, alfa1, ...
    vm_types: list[VmType] = field(default_factory=list)
    image: str | None = None
    user: str | None = None
    bucket_name: str | None = None


@dataclass(slots=True)
class Repair:
    """A fault in a legacy file that the reader fixed, or a default it applied."""

    code: str
    message: str


@dataclass(slots=True)
class WorkflowSpec:
    conceptual: ConceptualWorkflow
    execution: ExecutionSettings
    workflow_dir: Path
    environment: str = "LOCAL"
    database: DatabaseSettings | None = None
    cloud: CloudSettings | None = None
    source: Path | None = None
    repairs: list[Repair] = field(default_factory=list)

    @property
    def schema(self) -> str:
        """The database schema holding this workflow's relation tables (the original's ``"<tag>"``)."""
        return key(self.conceptual.tag)

    @property
    def expdir(self) -> Path:
        return Path(self.execution.expdir.replace("%=WFDIR%", str(self.workflow_dir)))

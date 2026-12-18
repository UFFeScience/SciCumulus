"""What the JSON API sends and receives. The interface's TypeScript types are generated from these."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

# "unfinished": the store shows work left and no process this interface started is running it (it
# may run elsewhere, or have stopped); "running": a run this interface started is still going.
ExecutionState = Literal["finished", "finished_with_errors", "running", "unfinished", "not_started"]


class Info(BaseModel):
    version: str
    database: str  # "SQLite (one store per workflow)" or the PostgreSQL URL without password
    dialect: Literal["sqlite", "postgresql"]
    folders: list[str]
    runs_allowed: bool


class RepairOut(BaseModel):
    code: str
    message: str


class ActivityBrief(BaseModel):
    tag: str
    operator: str


class ExecutionSummary(BaseModel):
    id: int
    tag: str
    state: ExecutionState
    started: datetime | None
    ended: datetime | None
    last_change: datetime | None
    elapsed: float | None  # seconds from the first attempt's start to the end (or the last change)
    activations: int
    finished: int
    failed: int  # FINISHED_WITH_ERROR
    running: int
    ready: int
    attempts: int
    workers: list[str]


class WorkflowSummary(BaseModel):
    id: str
    tag: str | None
    description: str
    file: str
    folder: str
    activities: list[ActivityBrief]
    model: str | None
    executions: int
    last_execution: ExecutionSummary | None
    repairs: list[RepairOut]
    error: str | None = None


class FieldOut(BaseModel):
    name: str
    type: str
    input: str | None
    output: str | None
    decimal_places: int | None
    operation: str | None


class RelationOut(BaseModel):
    name: str
    kind: Literal["Input", "Output"]
    dependency: str | None


class ActivityOut(BaseModel):
    tag: str
    operator: str
    description: str
    activation: str
    template: str | None
    extractor: str | None
    operands: list[str]
    relations: list[RelationOut]
    fields: list[FieldOut]


class ExecutionSettingsOut(BaseModel):
    tag: str
    exec_tag: str
    exec_model: str
    expdir: str
    input_files: dict[str, str]
    max_failure: int
    user_interaction: bool
    redundancy: bool
    reliability: float | None
    fail_on_nonzero_exit: bool
    cores: int | None


class WorkflowDetail(BaseModel):
    summary: WorkflowSummary
    environment: str
    description: str
    activities: list[ActivityOut]
    execution: ExecutionSettingsOut
    xml: str  # the file as it is on disk, with passwords hidden
    store: str  # where its provenance is kept
    editable: WorkflowIn | None  # the workflow as the editor shows it
    not_editable: str | None  # why the editor cannot show it


class ActivityState(BaseModel):
    tag: str
    operator: str
    status: str | None
    started: datetime | None
    ended: datetime | None
    inputs: list[str]
    outputs: list[str]
    activations: int
    finished: int
    failed: int
    running: int
    ready: int
    median_seconds: float | None


class RelationState(BaseModel):
    name: str
    kind: Literal["Input", "Output"]
    activity: str
    dependency: str | None
    tuples: int
    fields: list[str]


class ExecutionDetail(BaseModel):
    workflow: str
    summary: ExecutionSummary
    exec_model: str
    max_failure: int | None
    reliability: float | None
    redundancy: bool
    user_interaction: bool
    expdir: str | None
    activities: list[ActivityState]
    relations: list[RelationState]
    run: RunOut | None = None  # when the interface started it


class AttemptOut(BaseModel):
    taskid: int
    attempt: int
    activity: str
    worker: str | None
    slot: int | None
    machine: str | None
    started: datetime | None
    ended: datetime | None
    exit_status: int | None
    outcome: str
    error: str | None


class FieldSummary(BaseModel):
    name: str
    type: str
    distinct: int
    minimum: float | None
    maximum: float | None
    bins: list[int]  # a histogram of numeric fields over [minimum, maximum], empty otherwise


class RelationPage(BaseModel):
    name: str
    kind: Literal["Input", "Output"]
    activity: str
    table: str
    total: int  # tuples that match the filter
    offset: int
    columns: list[str]
    rows: list[list[float | int | str | None]]
    activations: list[int | None]  # the activation that read (Input) or wrote (Output) each row
    fields: list[FieldSummary]
    missing: list[MissingOutput] = Field(default_factory=list)


class MissingOutput(BaseModel):
    ik: int
    taskid: int
    status: str


class FileOut(BaseModel):
    path: str  # relative to the activation's workspace
    size: int
    recorded: bool  # listed in efile
    field: str | None  # efile.fieldname
    operation: str | None  # efile.foper
    template: bool  # efile.ftemplate
    instrumented: bool  # efile.finstrumented


class TupleOut(BaseModel):
    relation: str
    columns: list[str]
    rows: list[list[float | int | str | None]]


class ActivationDetail(BaseModel):
    taskid: int
    activity: str
    operator: str
    status: str | None
    failure_tries: int | None
    exit_status: int | None
    command: str | None  # as run, after instrumentation
    declared_command: str
    template: str | None
    workspace: str | None
    workspace_note: str | None  # why its files are not listed
    started: datetime | None
    ended: datetime | None
    stdout: str | None
    stderr: str | None
    attempts: list[AttemptOut]
    inputs: list[TupleOut]
    outputs: list[TupleOut]
    files: list[FileOut]
    max_failure: int | None


class FileContent(BaseModel):
    name: str
    size: int
    text: str | None  # None when the file is not text or too large
    truncated: bool


class LineageStep(BaseModel):
    relation: str
    kind: Literal["Input", "Output"]
    activity: str
    taskid: int | None  # the activation that read (Input) or wrote (Output) these tuples
    status: str | None
    columns: list[str]
    rows: list[list[float | int | str | None]]


class TableOut(BaseModel):
    schema_name: str
    name: str
    rows: int
    added: bool  # a table the original schema did not have


class QueryIn(BaseModel):
    sql: str = Field(max_length=100_000)


class QueryOut(BaseModel):
    columns: list[str]
    rows: list[list[float | int | str | bool | None]]
    truncated: bool
    seconds: float


class PhaseOut(BaseModel):
    activity: str
    a_start: float | None  # seconds from the execution's start
    a_end: float | None
    b_start: float | None
    b_end: float | None


class DurationStats(BaseModel):
    activity: str
    a_median: float | None
    b_median: float | None
    a_p10: float | None
    b_p10: float | None
    a_p90: float | None
    b_p90: float | None


class TupleDiff(BaseModel):
    line: int  # the line of the workflow's input file the tuple comes from (1 is the first tuple)
    a: list[float | int | str | None] | None
    b: list[float | int | str | None] | None
    why: str


class SettingDiff(BaseModel):
    name: str
    a: str | None
    b: str | None


class Comparison(BaseModel):
    a: ExecutionSummary
    b: ExecutionSummary
    phases: list[PhaseOut]
    durations: list[DurationStats]
    relation: str | None  # the final output relation compared
    columns: list[str]
    same: int
    only_a: int
    only_b: int
    differ: int
    differences: list[TupleDiff]  # at most 200
    input_relation: str | None
    input_columns: list[str]
    input_differences: list[TupleDiff]  # at most 200
    settings: list[SettingDiff]


# -- editing and running (step 2 of the interface) ------------------------------------------------
class FieldIn(BaseModel):
    name: str = Field(min_length=1)
    type: Literal["float", "string", "file"]
    input: bool = False
    output: bool = False
    decimal_places: int | None = None
    operation: Literal["MOVE", "COPY", "MOVE_DELETE", "COPY_DELETE"] | None = None


class ActivityIn(BaseModel):
    tag: str = Field(min_length=1)
    operator: Literal["MAP", "SPLIT_MAP", "REDUCE", "FILTER", "MR_QUERY", "SR_QUERY"]
    description: str = ""
    activation: str = ""
    template: str | None = None
    extractor: str | None = None
    operands: list[str] = Field(default_factory=list)
    input_relation: str = Field(min_length=1)
    output_relation: str = Field(min_length=1)
    dependency: str | None = None  # the activity whose output is this one's input
    fields: list[FieldIn]


class WorkflowIn(BaseModel):
    tag: str = Field(min_length=1)
    description: str = ""
    exec_tag: str = Field(min_length=1)
    exec_model: Literal["DYN_FAF", "STA_FAF", "DYN_FTF", "STA_FTF"]
    max_failure: int = Field(ge=1)
    user_interaction: bool = False
    redundancy: bool = False
    reliability: float | None = None
    cores: int | None = Field(default=None, ge=1)
    input_files: dict[str, str]
    activities: list[ActivityIn]


class SpecCheck(BaseModel):
    ok: bool
    errors: list[str]
    xml: str  # with passwords hidden
    warnings: list[str] = []


class RunIn(BaseModel):
    exec_tag: str | None = None
    restart: bool = False
    mode: Literal["local", "cluster", "cloud"] = "local"
    cores: int | None = Field(default=None, ge=1)
    listen: str | None = None  # cluster and cloud: the coordinator's address
    provider: str | None = None  # cloud
    workers: int | None = Field(default=None, ge=1)  # cloud
    options: dict[str, str] = Field(default_factory=dict)  # cloud provider options
    accept_cost: bool = False  # cloud providers that cost money


class RunOut(BaseModel):
    id: int
    workflow: str
    exec_tag: str
    mode: str
    command: list[str]
    started: datetime
    ended: datetime | None
    exit_status: int | None
    log: str  # the last lines of its output


WorkflowDetail.model_rebuild()
ExecutionDetail.model_rebuild()
RelationPage.model_rebuild()


class NewWorkflowIn(BaseModel):
    folder: str = Field(min_length=1)  # a new folder, relative to the first folder the interface shows
    workflow: WorkflowIn

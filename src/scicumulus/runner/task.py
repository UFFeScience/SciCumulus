"""What a worker receives to run one activation, and what it sends back.

Plain data only (strings, numbers, lists), so it maps directly onto the gRPC messages.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from scicumulus.model import FieldType, FileOperation, Operator


@dataclass(slots=True)
class OutputField:
    name: str  # upper case, as in ERelation.txt
    type: FieldType


@dataclass(slots=True)
class FileField:
    """A ``file`` field of the activation's input or output relation."""

    name: str  # upper case
    operation: FileOperation = FileOperation.MOVE
    instrumented: bool = False
    # the input file's path; None for a file that the activation produces
    source: str | None = None


@dataclass(slots=True)
class ActivationTask:
    taskid: int
    activity: str
    operator: Operator
    workspace: str
    command: str  # the activation as declared; tags are replaced on the worker
    workflow_dir: str
    experiment_dir: str
    # the input tuple whose values replace %=FIELD% (for REDUCE, the group's first tuple)
    input_key: int
    input_values: dict[str, str]  # upper-case field name → formatted value
    output_fields: list[OutputField]
    template: str | None = None
    extractor: str | None = None
    files: list[FileField] = field(default_factory=list)
    attempt: int = 1
    fail_on_nonzero_exit: bool = False
    timeout: float | None = None


@dataclass(slots=True)
class ProducedFile:
    field: str
    directory: str
    name: str
    size: int | None
    modified: datetime | None


@dataclass(slots=True)
class ActivationResult:
    taskid: int
    attempt: int
    succeeded: bool
    start: datetime
    end: datetime
    command_line: str = ""
    exit_status: int | None = None
    stdout: str = ""
    stderr: str = ""
    error: str | None = None
    # output tuples, each in the order of the task's output_fields
    tuples: list[list[str]] = field(default_factory=list)
    files: list[ProducedFile] = field(default_factory=list)

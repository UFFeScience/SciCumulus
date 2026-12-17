import datetime

from google.protobuf import timestamp_pb2 as _timestamp_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf.internal import enum_type_wrapper as _enum_type_wrapper
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class RegisterRequest(_message.Message):
    __slots__ = ("name", "hostname", "slots", "version")
    NAME_FIELD_NUMBER: _ClassVar[int]
    HOSTNAME_FIELD_NUMBER: _ClassVar[int]
    SLOTS_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    name: str
    hostname: str
    slots: int
    version: str
    def __init__(self, name: _Optional[str] = ..., hostname: _Optional[str] = ..., slots: _Optional[int] = ..., version: _Optional[str] = ...) -> None: ...

class RegisterReply(_message.Message):
    __slots__ = ("worker_id", "heartbeat_seconds", "lease_seconds", "workflow", "exec_tag", "over")
    WORKER_ID_FIELD_NUMBER: _ClassVar[int]
    HEARTBEAT_SECONDS_FIELD_NUMBER: _ClassVar[int]
    LEASE_SECONDS_FIELD_NUMBER: _ClassVar[int]
    WORKFLOW_FIELD_NUMBER: _ClassVar[int]
    EXEC_TAG_FIELD_NUMBER: _ClassVar[int]
    OVER_FIELD_NUMBER: _ClassVar[int]
    worker_id: str
    heartbeat_seconds: float
    lease_seconds: float
    workflow: str
    exec_tag: str
    over: bool
    def __init__(self, worker_id: _Optional[str] = ..., heartbeat_seconds: _Optional[float] = ..., lease_seconds: _Optional[float] = ..., workflow: _Optional[str] = ..., exec_tag: _Optional[str] = ..., over: _Optional[bool] = ...) -> None: ...

class ClaimRequest(_message.Message):
    __slots__ = ("worker_id", "free_slots", "wait_seconds")
    WORKER_ID_FIELD_NUMBER: _ClassVar[int]
    FREE_SLOTS_FIELD_NUMBER: _ClassVar[int]
    WAIT_SECONDS_FIELD_NUMBER: _ClassVar[int]
    worker_id: str
    free_slots: _containers.RepeatedScalarFieldContainer[int]
    wait_seconds: float
    def __init__(self, worker_id: _Optional[str] = ..., free_slots: _Optional[_Iterable[int]] = ..., wait_seconds: _Optional[float] = ...) -> None: ...

class ClaimReply(_message.Message):
    __slots__ = ("state", "assignments", "message")
    class State(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
        __slots__ = ()
        STATE_UNSPECIFIED: _ClassVar[ClaimReply.State]
        WORK: _ClassVar[ClaimReply.State]
        WAIT: _ClassVar[ClaimReply.State]
        DONE: _ClassVar[ClaimReply.State]
        EXCLUDED: _ClassVar[ClaimReply.State]
    STATE_UNSPECIFIED: ClaimReply.State
    WORK: ClaimReply.State
    WAIT: ClaimReply.State
    DONE: ClaimReply.State
    EXCLUDED: ClaimReply.State
    STATE_FIELD_NUMBER: _ClassVar[int]
    ASSIGNMENTS_FIELD_NUMBER: _ClassVar[int]
    MESSAGE_FIELD_NUMBER: _ClassVar[int]
    state: ClaimReply.State
    assignments: _containers.RepeatedCompositeFieldContainer[Assignment]
    message: str
    def __init__(self, state: _Optional[_Union[ClaimReply.State, str]] = ..., assignments: _Optional[_Iterable[_Union[Assignment, _Mapping]]] = ..., message: _Optional[str] = ...) -> None: ...

class Assignment(_message.Message):
    __slots__ = ("slot", "tasks")
    SLOT_FIELD_NUMBER: _ClassVar[int]
    TASKS_FIELD_NUMBER: _ClassVar[int]
    slot: int
    tasks: _containers.RepeatedCompositeFieldContainer[Task]
    def __init__(self, slot: _Optional[int] = ..., tasks: _Optional[_Iterable[_Union[Task, _Mapping]]] = ...) -> None: ...

class Task(_message.Message):
    __slots__ = ("taskid", "activity", "operator", "workspace", "command", "workflow_dir", "experiment_dir", "input_key", "input_values", "output_fields", "template", "extractor", "files", "attempt", "fail_on_nonzero_exit", "timeout_seconds")
    class InputValuesEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: str
        def __init__(self, key: _Optional[str] = ..., value: _Optional[str] = ...) -> None: ...
    TASKID_FIELD_NUMBER: _ClassVar[int]
    ACTIVITY_FIELD_NUMBER: _ClassVar[int]
    OPERATOR_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_FIELD_NUMBER: _ClassVar[int]
    COMMAND_FIELD_NUMBER: _ClassVar[int]
    WORKFLOW_DIR_FIELD_NUMBER: _ClassVar[int]
    EXPERIMENT_DIR_FIELD_NUMBER: _ClassVar[int]
    INPUT_KEY_FIELD_NUMBER: _ClassVar[int]
    INPUT_VALUES_FIELD_NUMBER: _ClassVar[int]
    OUTPUT_FIELDS_FIELD_NUMBER: _ClassVar[int]
    TEMPLATE_FIELD_NUMBER: _ClassVar[int]
    EXTRACTOR_FIELD_NUMBER: _ClassVar[int]
    FILES_FIELD_NUMBER: _ClassVar[int]
    ATTEMPT_FIELD_NUMBER: _ClassVar[int]
    FAIL_ON_NONZERO_EXIT_FIELD_NUMBER: _ClassVar[int]
    TIMEOUT_SECONDS_FIELD_NUMBER: _ClassVar[int]
    taskid: int
    activity: str
    operator: str
    workspace: str
    command: str
    workflow_dir: str
    experiment_dir: str
    input_key: int
    input_values: _containers.ScalarMap[str, str]
    output_fields: _containers.RepeatedCompositeFieldContainer[OutputField]
    template: str
    extractor: str
    files: _containers.RepeatedCompositeFieldContainer[FileField]
    attempt: int
    fail_on_nonzero_exit: bool
    timeout_seconds: float
    def __init__(self, taskid: _Optional[int] = ..., activity: _Optional[str] = ..., operator: _Optional[str] = ..., workspace: _Optional[str] = ..., command: _Optional[str] = ..., workflow_dir: _Optional[str] = ..., experiment_dir: _Optional[str] = ..., input_key: _Optional[int] = ..., input_values: _Optional[_Mapping[str, str]] = ..., output_fields: _Optional[_Iterable[_Union[OutputField, _Mapping]]] = ..., template: _Optional[str] = ..., extractor: _Optional[str] = ..., files: _Optional[_Iterable[_Union[FileField, _Mapping]]] = ..., attempt: _Optional[int] = ..., fail_on_nonzero_exit: _Optional[bool] = ..., timeout_seconds: _Optional[float] = ...) -> None: ...

class OutputField(_message.Message):
    __slots__ = ("name", "type")
    NAME_FIELD_NUMBER: _ClassVar[int]
    TYPE_FIELD_NUMBER: _ClassVar[int]
    name: str
    type: str
    def __init__(self, name: _Optional[str] = ..., type: _Optional[str] = ...) -> None: ...

class FileField(_message.Message):
    __slots__ = ("name", "operation", "instrumented", "source")
    NAME_FIELD_NUMBER: _ClassVar[int]
    OPERATION_FIELD_NUMBER: _ClassVar[int]
    INSTRUMENTED_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    name: str
    operation: str
    instrumented: bool
    source: str
    def __init__(self, name: _Optional[str] = ..., operation: _Optional[str] = ..., instrumented: _Optional[bool] = ..., source: _Optional[str] = ...) -> None: ...

class Result(_message.Message):
    __slots__ = ("taskid", "attempt", "succeeded", "start", "end", "command_line", "exit_status", "stdout", "stderr", "error", "tuples", "files")
    TASKID_FIELD_NUMBER: _ClassVar[int]
    ATTEMPT_FIELD_NUMBER: _ClassVar[int]
    SUCCEEDED_FIELD_NUMBER: _ClassVar[int]
    START_FIELD_NUMBER: _ClassVar[int]
    END_FIELD_NUMBER: _ClassVar[int]
    COMMAND_LINE_FIELD_NUMBER: _ClassVar[int]
    EXIT_STATUS_FIELD_NUMBER: _ClassVar[int]
    STDOUT_FIELD_NUMBER: _ClassVar[int]
    STDERR_FIELD_NUMBER: _ClassVar[int]
    ERROR_FIELD_NUMBER: _ClassVar[int]
    TUPLES_FIELD_NUMBER: _ClassVar[int]
    FILES_FIELD_NUMBER: _ClassVar[int]
    taskid: int
    attempt: int
    succeeded: bool
    start: _timestamp_pb2.Timestamp
    end: _timestamp_pb2.Timestamp
    command_line: str
    exit_status: int
    stdout: str
    stderr: str
    error: str
    tuples: _containers.RepeatedCompositeFieldContainer[Row]
    files: _containers.RepeatedCompositeFieldContainer[ProducedFile]
    def __init__(self, taskid: _Optional[int] = ..., attempt: _Optional[int] = ..., succeeded: _Optional[bool] = ..., start: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., end: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., command_line: _Optional[str] = ..., exit_status: _Optional[int] = ..., stdout: _Optional[str] = ..., stderr: _Optional[str] = ..., error: _Optional[str] = ..., tuples: _Optional[_Iterable[_Union[Row, _Mapping]]] = ..., files: _Optional[_Iterable[_Union[ProducedFile, _Mapping]]] = ...) -> None: ...

class Row(_message.Message):
    __slots__ = ("values",)
    VALUES_FIELD_NUMBER: _ClassVar[int]
    values: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, values: _Optional[_Iterable[str]] = ...) -> None: ...

class ProducedFile(_message.Message):
    __slots__ = ("field", "directory", "name", "size", "modified")
    FIELD_FIELD_NUMBER: _ClassVar[int]
    DIRECTORY_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    SIZE_FIELD_NUMBER: _ClassVar[int]
    MODIFIED_FIELD_NUMBER: _ClassVar[int]
    field: str
    directory: str
    name: str
    size: int
    modified: _timestamp_pb2.Timestamp
    def __init__(self, field: _Optional[str] = ..., directory: _Optional[str] = ..., name: _Optional[str] = ..., size: _Optional[int] = ..., modified: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class CompleteRequest(_message.Message):
    __slots__ = ("worker_id", "result")
    WORKER_ID_FIELD_NUMBER: _ClassVar[int]
    RESULT_FIELD_NUMBER: _ClassVar[int]
    worker_id: str
    result: Result
    def __init__(self, worker_id: _Optional[str] = ..., result: _Optional[_Union[Result, _Mapping]] = ...) -> None: ...

class CompleteReply(_message.Message):
    __slots__ = ("accepted",)
    ACCEPTED_FIELD_NUMBER: _ClassVar[int]
    accepted: bool
    def __init__(self, accepted: _Optional[bool] = ...) -> None: ...

class AttemptRef(_message.Message):
    __slots__ = ("taskid", "attempt")
    TASKID_FIELD_NUMBER: _ClassVar[int]
    ATTEMPT_FIELD_NUMBER: _ClassVar[int]
    taskid: int
    attempt: int
    def __init__(self, taskid: _Optional[int] = ..., attempt: _Optional[int] = ...) -> None: ...

class HeartbeatRequest(_message.Message):
    __slots__ = ("worker_id", "running")
    WORKER_ID_FIELD_NUMBER: _ClassVar[int]
    RUNNING_FIELD_NUMBER: _ClassVar[int]
    worker_id: str
    running: _containers.RepeatedCompositeFieldContainer[AttemptRef]
    def __init__(self, worker_id: _Optional[str] = ..., running: _Optional[_Iterable[_Union[AttemptRef, _Mapping]]] = ...) -> None: ...

class HeartbeatReply(_message.Message):
    __slots__ = ("cancel", "done")
    CANCEL_FIELD_NUMBER: _ClassVar[int]
    DONE_FIELD_NUMBER: _ClassVar[int]
    cancel: _containers.RepeatedCompositeFieldContainer[AttemptRef]
    done: bool
    def __init__(self, cancel: _Optional[_Iterable[_Union[AttemptRef, _Mapping]]] = ..., done: _Optional[bool] = ...) -> None: ...

class LeaveRequest(_message.Message):
    __slots__ = ("worker_id",)
    WORKER_ID_FIELD_NUMBER: _ClassVar[int]
    worker_id: str
    def __init__(self, worker_id: _Optional[str] = ...) -> None: ...

class LeaveReply(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

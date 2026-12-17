"""Tasks and results to and from protocol messages."""

from __future__ import annotations

from datetime import UTC, datetime

from google.protobuf.timestamp_pb2 import Timestamp

from scicumulus.model import FieldType, FileOperation, Operator
from scicumulus.rpc.v1 import coordinator_pb2 as pb
from scicumulus.runner.task import ActivationResult, ActivationTask, FileField, OutputField, ProducedFile


def _timestamp(value: datetime) -> Timestamp:
    stamp = Timestamp()
    stamp.FromDatetime(value.astimezone(UTC))
    return stamp


def _datetime(stamp: Timestamp) -> datetime:
    return stamp.ToDatetime(tzinfo=UTC)


def task_to_pb(task: ActivationTask) -> pb.Task:
    message = pb.Task(
        taskid=task.taskid,
        activity=task.activity,
        operator=task.operator.value,
        workspace=task.workspace,
        command=task.command,
        workflow_dir=task.workflow_dir,
        experiment_dir=task.experiment_dir,
        input_key=task.input_key,
        input_values=task.input_values,
        output_fields=[pb.OutputField(name=f.name, type=f.type.value) for f in task.output_fields],
        files=[
            pb.FileField(
                name=f.name, operation=f.operation.value, instrumented=f.instrumented, source=f.source
            )
            for f in task.files
        ],
        attempt=task.attempt,
        fail_on_nonzero_exit=task.fail_on_nonzero_exit,
    )
    if task.template is not None:
        message.template = task.template
    if task.extractor is not None:
        message.extractor = task.extractor
    if task.timeout is not None:
        message.timeout_seconds = task.timeout
    return message


def task_from_pb(message: pb.Task) -> ActivationTask:
    return ActivationTask(
        taskid=message.taskid,
        activity=message.activity,
        operator=Operator(message.operator),
        workspace=message.workspace,
        command=message.command,
        workflow_dir=message.workflow_dir,
        experiment_dir=message.experiment_dir,
        input_key=message.input_key,
        input_values=dict(message.input_values),
        output_fields=[OutputField(f.name, FieldType(f.type)) for f in message.output_fields],
        template=message.template if message.HasField("template") else None,
        extractor=message.extractor if message.HasField("extractor") else None,
        files=[
            FileField(
                f.name,
                FileOperation(f.operation),
                f.instrumented,
                f.source if f.HasField("source") else None,
            )
            for f in message.files
        ],
        attempt=message.attempt,
        fail_on_nonzero_exit=message.fail_on_nonzero_exit,
        timeout=message.timeout_seconds if message.HasField("timeout_seconds") else None,
    )


def result_to_pb(result: ActivationResult) -> pb.Result:
    message = pb.Result(
        taskid=result.taskid,
        attempt=result.attempt,
        succeeded=result.succeeded,
        start=_timestamp(result.start),
        end=_timestamp(result.end),
        command_line=result.command_line,
        stdout=result.stdout,
        stderr=result.stderr,
        tuples=[pb.Row(values=row) for row in result.tuples],
    )
    if result.exit_status is not None:
        message.exit_status = result.exit_status
    if result.error is not None:
        message.error = result.error
    for f in result.files:
        produced = pb.ProducedFile(field=f.field, directory=f.directory, name=f.name)
        if f.size is not None:
            produced.size = f.size
        if f.modified is not None:
            produced.modified.CopyFrom(_timestamp(f.modified))
        message.files.append(produced)
    return message


def result_from_pb(message: pb.Result) -> ActivationResult:
    return ActivationResult(
        taskid=message.taskid,
        attempt=message.attempt,
        succeeded=message.succeeded,
        start=_datetime(message.start),
        end=_datetime(message.end),
        command_line=message.command_line,
        exit_status=message.exit_status if message.HasField("exit_status") else None,
        stdout=message.stdout,
        stderr=message.stderr,
        error=message.error if message.HasField("error") else None,
        tuples=[list(row.values) for row in message.tuples],
        files=[
            ProducedFile(
                f.field,
                f.directory,
                f.name,
                f.size if f.HasField("size") else None,
                _datetime(f.modified) if f.HasField("modified") else None,
            )
            for f in message.files
        ],
    )

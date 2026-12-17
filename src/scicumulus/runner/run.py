"""Run one activation: instrument, execute, extract (the original's ``CActivation``).

1. **instrument**: create the workspace, bring the input files in, copy the template,
   replace ``%=FIELD%``, ``%=WFDIR%`` and ``%=EXPDIR%`` in the command, the extractor,
   the template files and instrumented input files, and remove a stale ``ERelation.txt``.
2. **execute**: ``bash -c <command>`` in the workspace, with standard output and error
   in ``EResult.txt`` and ``EErr.txt``. The command is not rewritten.
3. **extract**: run the extractor if there is one, then read ``ERelation.txt`` (a header
   line, then values separated by ``;``). A field missing from it is taken from the input
   tuple; if it is not there either, the activation fails.

A non-zero exit code alone is not a failure, as in the original, unless the workflow sets
``fail_on_nonzero_exit``.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from scicumulus.engine.values import FieldValueError, parse_value, replace_tags
from scicumulus.model import FieldType, FileOperation, Operator
from scicumulus.runner.guard import guard
from scicumulus.runner.task import ActivationResult, ActivationTask, ProducedFile

RELATION_FILE = "ERelation.txt"
RESULT_FILE = "EResult.txt"
ERROR_FILE = "EErr.txt"
# Standard output and error kept in the provenance database, per activation.
MAX_CAPTURE = 256 * 1024


class ActivationError(Exception):
    """The activation failed in one of its steps; the message says which and why."""


def run_activation(task: ActivationTask, cancel: threading.Event | None = None) -> ActivationResult:
    """Instrument, execute and extract one activation. Setting ``cancel`` stops its command."""
    result = ActivationResult(task.taskid, task.attempt, succeeded=False, start=_now(), end=_now())
    workspace = Path(task.workspace)
    try:
        values, command, extractor = _instrument(task, workspace)
        result.command_line = command
        result.exit_status = _execute(command, workspace, task.timeout, cancel)
        result.stdout = _read_capped(workspace / RESULT_FILE)
        result.stderr = _read_capped(workspace / ERROR_FILE)
        if task.fail_on_nonzero_exit and result.exit_status != 0:
            raise ActivationError(f"execute: the command exited with status {result.exit_status}")
        result.tuples, result.files = _extract(task, workspace, values, extractor)
        result.succeeded = True
    except ActivationError as e:
        result.error = str(e)
    except OSError as e:
        result.error = f"{e.__class__.__name__}: {e}"
    result.end = _now()
    return result


# -- instrument -----------------------------------------------------------------------------------
def _instrument(task: ActivationTask, workspace: Path) -> tuple[dict[str, str], str, str | None]:
    try:
        workspace.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise ActivationError(f"instrument: cannot create the workspace {workspace}: {e.strerror}") from e
    values = dict(task.input_values)
    for f in task.files:
        if f.source is None:
            continue
        path = _bring_file(Path(f.source), workspace, f.operation)
        values[f.name] = str(path)

    def tags(text: str) -> str:
        return replace_tags(text, values, task.workflow_dir, task.experiment_dir)

    if task.template:
        template = Path(tags(task.template))
        if not template.is_dir():
            raise ActivationError(f"instrument: the template folder {template} does not exist")
        for entry in sorted(template.iterdir()):
            if entry.name.startswith("."):
                continue
            target = workspace / entry.name
            if entry.is_dir():
                shutil.copytree(entry, target, dirs_exist_ok=True)
            else:
                shutil.copy2(entry, target)
            for path in [target] if target.is_file() else sorted(p for p in target.rglob("*") if p.is_file()):
                _instrument_file(path, tags)
    for f in task.files:
        if f.instrumented and f.name in values and Path(values[f.name]).is_file():
            _instrument_file(Path(values[f.name]), tags)

    (workspace / RELATION_FILE).unlink(missing_ok=True)
    return values, tags(task.command), tags(task.extractor) if task.extractor else None


def _bring_file(source: Path, workspace: Path, operation: FileOperation) -> Path:
    target = workspace / source.name
    if source.resolve() == target.resolve() or (not source.exists() and target.exists()):
        return target  # already here (a retry after a move)
    if not source.exists():
        raise ActivationError(f"instrument: input file {source} does not exist")
    if operation in (FileOperation.COPY, FileOperation.COPY_DELETE):
        shutil.copy2(source, target)
    else:
        shutil.move(source, target)
    return target


def _instrument_file(path: Path, tags: Callable[[str], str]) -> None:
    """Replace tags in a text file; binary files and files without tags are left alone."""
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return
    if "%=" in text:
        path.write_text(tags(text), encoding="utf-8")


# -- execute --------------------------------------------------------------------------------------
def _execute(command: str, workspace: Path, timeout: float | None, cancel: threading.Event | None) -> int:
    for name in (RESULT_FILE, ERROR_FILE):
        (workspace / name).unlink(missing_ok=True)
    with open(workspace / RESULT_FILE, "wb") as out, open(workspace / ERROR_FILE, "wb") as err:
        process = subprocess.Popen(
            ["/bin/bash", "-c", command],
            cwd=workspace,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            start_new_session=True,  # its own process group, so all of it can be stopped
        )
        guard.watch(process.pid)  # stopped even if this process is killed outright
        try:
            code = _wait(process, timeout, cancel)
        except subprocess.TimeoutExpired:
            _kill_group(process)
            raise ActivationError(
                f"execute: the command ran longer than {timeout:g} s and was stopped"
            ) from None
        except BaseException:
            _kill_group(process)
            raise
        finally:
            guard.release(process.pid)
    return 128 - code if code < 0 else code  # killed by a signal: 128 + signal, as bash reports it


class Cancelled(ActivationError):
    pass


def _wait(process: subprocess.Popen[bytes], timeout: float | None, cancel: threading.Event | None) -> int:
    if cancel is None:
        return process.wait(timeout=timeout)
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        if cancel.is_set():
            _kill_group(process)
            raise Cancelled("execute: cancelled")
        step = 0.1 if deadline is None else min(0.1, max(0.0, deadline - time.monotonic()))
        try:
            return process.wait(timeout=step)
        except subprocess.TimeoutExpired:
            if deadline is not None and time.monotonic() >= deadline:
                raise


def _kill_group(process: subprocess.Popen[bytes]) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


# -- extract --------------------------------------------------------------------------------------
def _extract(
    task: ActivationTask, workspace: Path, values: dict[str, str], extractor: str | None
) -> tuple[list[list[str]], list[ProducedFile]]:
    if extractor:
        _execute_extractor(extractor, workspace, task.timeout)
    path = workspace / RELATION_FILE
    if not path.exists():
        raise ActivationError(f"extract: {RELATION_FILE} was not written")
    lines = [line for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]
    if not lines:
        raise ActivationError(f"extract: {RELATION_FILE} is empty")
    header = _split(lines[0])
    rows = lines[1:]
    if task.operator in (Operator.MAP, Operator.REDUCE):
        if not rows:
            raise ActivationError(f"extract: {RELATION_FILE} has a header but no values")
        rows = rows[:1]
    elif task.operator is Operator.FILTER:
        rows = rows[:1]  # no row: the tuple was filtered out
    elif task.operator is not Operator.SPLIT_MAP:
        raise ActivationError(f"extract: {task.operator} does not run programs")

    tuples = []
    produced: list[ProducedFile] = []
    for row in rows:
        cells = _split(row)
        if len(cells) != len(header):
            raise ActivationError(
                f"extract: {RELATION_FILE} has {len(header)} fields but {len(cells)} values in line {row!r}"
            )
        extracted = {h.upper(): v for h, v in zip(header, cells, strict=True)}
        output = []
        for f in task.output_fields:
            if f.name in extracted:
                value = extracted[f.name]
            elif f.name in values:
                value = values[f.name]
            else:
                raise ActivationError(f"extract: the value for the {f.name} is missing")
            if f.type is FieldType.FLOAT:
                try:
                    parse_value(value, f.type, f.name)
                except FieldValueError as e:
                    raise ActivationError(f"extract: {e}") from None
            elif f.type is FieldType.FILE and value:
                file_path = Path(value) if Path(value).is_absolute() else workspace / value
                produced.append(_produced(f.name, file_path))
                value = str(file_path)
            output.append(value)
        tuples.append(output)
    return tuples, produced


def _execute_extractor(extractor: str, workspace: Path, timeout: float | None) -> None:
    try:
        subprocess.run(
            ["/bin/bash", "-c", extractor],
            cwd=workspace,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise ActivationError(f"extract: the extractor ran longer than {timeout:g} s") from None


def _split(line: str) -> list[str]:
    """Split like Java's ``String.split(";")``: trailing empty values are dropped."""
    cells = [c.strip() for c in line.split(";")]
    while len(cells) > 1 and cells[-1] == "":
        cells.pop()
    return cells


def _produced(name: str, path: Path) -> ProducedFile:
    try:
        stat = path.stat()
        return ProducedFile(
            name, str(path.parent), path.name, stat.st_size, datetime.fromtimestamp(stat.st_mtime, UTC)
        )
    except OSError:
        return ProducedFile(name, str(path.parent), path.name, None, None)


def _read_capped(path: Path) -> str:
    try:
        with open(path, "rb") as f:
            data = f.read(MAX_CAPTURE + 1)
    except OSError:
        return ""
    text = data[:MAX_CAPTURE].decode("utf-8", errors="replace")
    return text + "\n[truncated]" if len(data) > MAX_CAPTURE else text


def _now() -> datetime:
    return datetime.now(UTC)

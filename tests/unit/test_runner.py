"""Instrument, execute and extract for each operator, with small shell programs."""

import os
import time
from pathlib import Path

import pytest

from scicumulus.model import FieldType, FileOperation, Operator
from scicumulus.runner import (
    ERROR_FILE,
    RELATION_FILE,
    RESULT_FILE,
    ActivationTask,
    FileField,
    OutputField,
    run_activation,
)

F = FieldType.FLOAT


def task(tmp_path: Path, command: str, operator: Operator = Operator.MAP, **kw: object) -> ActivationTask:
    defaults: dict[str, object] = {
        "taskid": 1,
        "activity": "act1",
        "operator": operator,
        "workspace": str(tmp_path / "exp" / "act1" / "0"),
        "command": command,
        "workflow_dir": str(tmp_path),
        "experiment_dir": str(tmp_path / "exp"),
        "input_key": 1,
        "input_values": {"ID": "0", "T1": "12", "T2": "34"},
        "output_fields": [OutputField("ID", F), OutputField("T2", F)],
    }
    defaults.update(kw)
    return ActivationTask(**defaults)  # type: ignore[arg-type]


def relation(text: str) -> str:
    """A command that writes ERelation.txt."""
    return f"printf '{text}' > {RELATION_FILE}"


# -- MAP ------------------------------------------------------------------------------------------
def test_map_replaces_tags_and_extracts_one_tuple(tmp_path: Path) -> None:
    result = run_activation(task(tmp_path, relation(r"ID;T2\n%=ID%;%=T2%\n") + "; echo out; echo err >&2"))
    assert result.succeeded, result.error
    assert result.tuples == [["0", "34"]]
    assert result.command_line == f"printf 'ID;T2\\n0;34\\n' > {RELATION_FILE}; echo out; echo err >&2"
    assert (result.exit_status, result.stdout, result.stderr) == (0, "out\n", "err\n")
    ws = Path(task(tmp_path, "").workspace)
    assert (ws / RESULT_FILE).read_text() == "out\n"
    assert (ws / ERROR_FILE).read_text() == "err\n"
    assert result.start <= result.end


def test_map_takes_missing_fields_from_the_input_tuple(tmp_path: Path) -> None:
    result = run_activation(task(tmp_path, relation(r"t2\n99\n")))
    assert result.succeeded and result.tuples == [["0", "99"]]


def test_map_fails_when_a_field_is_nowhere(tmp_path: Path) -> None:
    t = task(tmp_path, relation(r"ID\n5\n"), output_fields=[OutputField("ID", F), OutputField("Z", F)])
    result = run_activation(t)
    assert not result.succeeded
    assert result.error == "extract: the value for the Z is missing"


@pytest.mark.parametrize(
    ("command", "error"),
    [
        ("true", "extract: ERelation.txt was not written"),
        (f": > {RELATION_FILE}", "extract: ERelation.txt is empty"),
        (relation(r"ID;T2\n"), "extract: ERelation.txt has a header but no values"),
        (relation(r"ID;T2\n1\n"), "extract: ERelation.txt has 2 fields but 1 values"),
        (relation(r"ID;T2\n1;x\n"), "extract: field T2 is a float, but the value is 'x'"),
    ],
)
def test_map_extraction_failures(tmp_path: Path, command: str, error: str) -> None:
    result = run_activation(task(tmp_path, command))
    assert not result.succeeded
    assert result.error is not None and result.error.startswith(error)


def test_non_zero_exit_is_not_a_failure_unless_asked(tmp_path: Path) -> None:
    command = relation(r"ID;T2\n1;2\n") + "; exit 3"
    result = run_activation(task(tmp_path, command))
    assert result.succeeded and result.exit_status == 3
    result = run_activation(task(tmp_path, command, fail_on_nonzero_exit=True))
    assert not result.succeeded and result.error == "execute: the command exited with status 3"


def test_a_stale_relation_file_is_removed_before_running(tmp_path: Path) -> None:
    ws = Path(task(tmp_path, "").workspace)
    ws.mkdir(parents=True)
    (ws / RELATION_FILE).write_text("ID;T2\n1;2\n")
    result = run_activation(task(tmp_path, "exit 124"))
    assert not result.succeeded and result.error == "extract: ERelation.txt was not written"


def test_user_redirects_are_not_rewritten(tmp_path: Path) -> None:
    command = "echo one > mine.txt; echo two > mine.txt; echo three >> mine.txt; " + relation(r"ID;T2\n1;2\n")
    result = run_activation(task(tmp_path, command))
    assert result.succeeded
    assert (Path(task(tmp_path, "").workspace) / "mine.txt").read_text() == "two\nthree\n"


def test_timeout_stops_the_whole_process_group(tmp_path: Path) -> None:
    marker = tmp_path / "survived"
    command = f"(sleep 2; touch {marker}) & sleep 30"
    started = time.monotonic()
    result = run_activation(task(tmp_path, command, timeout=0.5))
    assert time.monotonic() - started < 5
    assert (
        not result.succeeded and result.error == "execute: the command ran longer than 0.5 s and was stopped"
    )
    time.sleep(2.5)
    assert not marker.exists()


def test_exit_by_signal_is_reported_like_bash(tmp_path: Path) -> None:
    result = run_activation(task(tmp_path, relation(r"ID;T2\n1;2\n") + "; kill -9 $$"))
    assert result.exit_status == 137


def test_template_is_copied_and_instrumented(tmp_path: Path) -> None:
    template = tmp_path / "template"
    (template / "sub").mkdir(parents=True)
    script = template / "experiment.cmd"
    script.write_text(
        "#!/bin/bash\nprintf 'ID;T2\\n%=ID%;%=T2%\\n' > ERelation.txt\necho %=WFDIR% %=EXPDIR%\n"
    )
    script.chmod(0o755)
    (template / "sub" / "conf.txt").write_text("id=%=ID%\n")
    (template / ".hidden").write_text("x")
    (template / "data.bin").write_bytes(b"\xff\xfe%=ID%")
    result = run_activation(task(tmp_path, "./experiment.cmd", template="%=WFDIR%/template"))
    assert result.succeeded, result.error
    assert result.tuples == [["0", "34"]]
    assert result.stdout == f"{tmp_path} {tmp_path}/exp/\n"
    ws = Path(task(tmp_path, "").workspace)
    assert (ws / "sub" / "conf.txt").read_text() == "id=0\n"
    assert (ws / "data.bin").read_bytes() == b"\xff\xfe%=ID%"
    assert not (ws / ".hidden").exists()
    assert os.access(ws / "experiment.cmd", os.X_OK)


def test_missing_template_fails_in_instrument(tmp_path: Path) -> None:
    result = run_activation(task(tmp_path, "true", template="%=WFDIR%/nope"))
    assert (
        not result.succeeded
        and result.error is not None
        and result.error.startswith("instrument: the template")
    )


def test_input_files_are_moved_or_copied_into_the_workspace(tmp_path: Path) -> None:
    (tmp_path / "exp").mkdir()
    moved, copied = tmp_path / "exp" / "a.txt", tmp_path / "exp" / "b.txt"
    moved.write_text("value %=ID%\n")
    copied.write_text("b\n")
    files = [
        FileField("A", FileOperation.MOVE, True, str(moved)),
        FileField("B", FileOperation.COPY, False, str(copied)),
        FileField("OUT", FileOperation.MOVE, False, None),
    ]
    outputs = [OutputField("ID", F), OutputField("A", FieldType.FILE), OutputField("OUT", FieldType.FILE)]
    command = "cat %=A% %=B% > result.txt; " + relation(r"ID;OUT\n%=ID%;result.txt\n")
    t = task(tmp_path, command, files=files, output_fields=outputs)
    result = run_activation(t)
    assert result.succeeded, result.error
    ws = Path(t.workspace)
    assert not moved.exists() and copied.exists()
    assert (ws / "result.txt").read_text() == "value 0\nb\n"
    assert result.tuples == [["0", str(ws / "a.txt"), str(ws / "result.txt")]]
    assert [(f.field, f.name, f.size) for f in result.files] == [("A", "a.txt", 8), ("OUT", "result.txt", 10)]
    # a retry finds the moved file in the workspace
    assert run_activation(t).succeeded


def test_extractor_writes_the_relation(tmp_path: Path) -> None:
    result = run_activation(
        task(tmp_path, "echo 77 > value.txt", extractor=r"printf 'T2\n%s\n' $(cat value.txt) > ERelation.txt")
    )
    assert result.succeeded and result.tuples == [["0", "77"]]


# -- FILTER ---------------------------------------------------------------------------------------
def test_filter_keeps_or_drops_the_tuple(tmp_path: Path) -> None:
    keep = run_activation(task(tmp_path / "a", relation(r"ID;T1;T2\n0;12;34\n"), Operator.FILTER))
    drop = run_activation(task(tmp_path / "b", relation(r"ID;T1;T2\n"), Operator.FILTER))
    assert keep.succeeded and keep.tuples == [["0", "34"]]
    assert drop.succeeded and drop.tuples == []


def test_filter_failures_are_failures(tmp_path: Path) -> None:
    # the original marked these FINISHED with no output; now they are retried like MAP
    result = run_activation(task(tmp_path, "true", Operator.FILTER))
    assert not result.succeeded


# -- SPLIT_MAP ------------------------------------------------------------------------------------
def test_split_map_produces_one_tuple_per_line(tmp_path: Path) -> None:
    command = "{ echo 'ID;T2'; for i in 0 1 2; do echo \"$i;%=T2%\"; done; } > ERelation.txt"
    result = run_activation(task(tmp_path, command, Operator.SPLIT_MAP))
    assert result.succeeded and result.tuples == [["0", "34"], ["1", "34"], ["2", "34"]]
    empty = run_activation(task(tmp_path / "e", relation(r"ID;T2\n"), Operator.SPLIT_MAP))
    assert empty.succeeded and empty.tuples == []


def test_java_style_split_drops_trailing_empty_values(tmp_path: Path) -> None:
    result = run_activation(task(tmp_path, relation(r"ID;T2;\n1;2;\n"), Operator.SPLIT_MAP))
    assert result.succeeded and result.tuples == [["1", "2"]]


# -- REDUCE ---------------------------------------------------------------------------------------
def test_reduce_reads_its_fragment(tmp_path: Path) -> None:
    t = task(tmp_path, "", Operator.REDUCE)
    ws = Path(t.workspace)
    ws.mkdir(parents=True)
    (ws / "IMod1Act1.hfrag").write_text("ID;T1;T2\n4;2000;2300\n5;2000;9000\n")
    t.command = (
        "awk -F';' 'NR>1 {if (min==\"\" || $1<min) min=$1; t1=$2; s+=$3} "
        'END {print "ID;T1;T2"; print min";"t1";"s}\' IMod1Act1.hfrag > ERelation.txt'
    )
    t.input_values = {"ID": "4", "T1": "2000", "T2": "2300"}
    result = run_activation(t)
    assert result.succeeded, result.error
    assert result.tuples == [["4", "11300"]]

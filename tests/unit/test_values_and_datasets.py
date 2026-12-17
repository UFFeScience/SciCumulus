from pathlib import Path

import pytest

from scicumulus.engine.dataset import DatasetError, read_dataset
from scicumulus.engine.values import FieldValueError, format_value, parse_value, replace_tags
from scicumulus.model import FieldDecl, FieldType
from tests.conftest import EXAMPLES

F = FieldType.FLOAT


@pytest.mark.parametrize(
    ("value", "places", "text"),
    [
        (34.0, 0, "34"),
        (2.5, 0, "2"),  # half-even, as Java's DecimalFormat
        (3.5, 0, "4"),
        (0.125, 2, "0.12"),
        (1.5, 3, "1.500"),
        (-0.4, 0, "-0"),
        (1e20, 0, "100000000000000000000"),
        (34.0, None, "34"),
        (0.5, None, "0.5"),
        (None, 0, ""),
    ],
)
def test_format_float(value: float | None, places: int | None, text: str) -> None:
    assert format_value(value, F, places) == text


def test_format_string_and_file() -> None:
    assert format_value("a b", FieldType.STRING, None) == "a b"
    assert format_value("/x/y.txt", FieldType.FILE, 0) == "/x/y.txt"


def test_parse_value() -> None:
    assert parse_value(" 34 ", F, "T2") == 34.0
    assert parse_value("", F, "T2") is None
    assert parse_value("abc", FieldType.STRING, "S") == "abc"
    with pytest.raises(FieldValueError, match="field T2 is a float, but the value is '3,4'"):
        parse_value("3,4", F, "T2")


def test_replace_tags() -> None:
    text = "run %=ID% %=T2% %=id% %=WFDIR%/bin %=EXPDIR%out"
    assert (
        replace_tags(text, {"ID": "0", "t2": "34"}, "/wf", "/wf/exp") == "run 0 34 %=id% /wf/bin /wf/exp/out"
    )


def fields(*names: str, ftype: FieldType = F) -> list[FieldDecl]:
    return [FieldDecl(name=n, type=ftype, decimal_places=0) for n in names]


def test_read_example_dataset() -> None:
    rows = read_dataset(EXAMPLES / "example_1" / "exp" / "Input.dataset", fields("ID", "T1", "T2"))
    assert rows == [
        {"id": 0.0, "t1": 12.0, "t2": 34.0},
        {"id": 1.0, "t1": 45.0, "t2": 23.0},
        {"id": 2.0, "t1": 56.0, "t2": 90.0},
    ]


def test_example_4_needs_the_dataset_with_the_f_column() -> None:
    declared = fields("ID", "T1", "T2", "F")
    with pytest.raises(DatasetError, match="has no column for field"):
        read_dataset(EXAMPLES / "example_4" / "exp" / "Input-without-F.dataset", declared)
    rows = read_dataset(EXAMPLES / "example_4" / "exp" / "Input.dataset", declared)
    assert [r["f"] for r in rows] == [1.0, 1.0, 1.0]  # the first line ends with a tab


def test_columns_are_matched_by_name(tmp_path: Path) -> None:
    path = tmp_path / "in.dataset"
    path.write_text("t2;Id\n5;1\n\n")
    assert read_dataset(path, fields("ID", "T2")) == [{"id": 1.0, "t2": 5.0}]


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("", "is empty"),
        ("ID;T2;X\n1;2;3\n", r"column\(s\) X, which are not fields"),
        ("ID\n1\n", r"no column for field\(s\) T2"),
        ("ID;T2;id\n1;2;3\n", "which are not fields|repeats a column"),
        ("ID;T2\n1;2;3\n", "line 2: 3 values for 2 columns"),
        ("ID;T2\n1;x\n", "line 2: field T2 is a float"),
    ],
)
def test_invalid_datasets(tmp_path: Path, content: str, message: str) -> None:
    path = tmp_path / "in.dataset"
    path.write_text(content)
    with pytest.raises(DatasetError, match=message):
        read_dataset(path, fields("ID", "T2"))


def test_missing_dataset(tmp_path: Path) -> None:
    with pytest.raises(DatasetError, match="cannot read dataset"):
        read_dataset(tmp_path / "none.dataset", fields("ID"))

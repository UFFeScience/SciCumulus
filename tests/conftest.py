from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
EXAMPLE_NAMES = ["example_1", "example_2", "example_3", "example_4", "example_5", "workflow_1"]


@pytest.fixture
def examples() -> Path:
    return EXAMPLES

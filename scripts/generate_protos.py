"""Generate the Python code for the gRPC protocol: ``uv run python scripts/generate_protos.py``.

The generated files are committed, so installing SciCumulus needs no protobuf compiler;
a test checks that they match the .proto file.
"""

from __future__ import annotations

import sys
from pathlib import Path

from grpc_tools import protoc

ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path("scicumulus/rpc/v1/coordinator.proto")


def generate(src: Path, out: Path) -> None:
    include = Path(protoc.__file__).parent / "_proto"
    status = protoc.main(
        [
            "protoc",
            f"-I{src}",
            f"-I{include}",
            f"--python_out={out}",
            f"--pyi_out={out}",
            f"--grpc_python_out={out}",
            str(src / SOURCE),
        ]
    )
    if status != 0:
        raise SystemExit(f"protoc failed with status {status}")


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "src"
    generate(ROOT / "src", out)

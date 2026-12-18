"""Print the API's OpenAPI schema, from which ``ui/src/api-types.ts`` is generated.

uv run python -m scicumulus.web.openapi > ui/openapi.json
"""

from __future__ import annotations

import json
from pathlib import Path

from scicumulus.web.api import create_app
from scicumulus.web.workspace import Workspace


def schema() -> str:
    return (
        json.dumps(create_app(Workspace([Path(".")]), static=None).openapi(), indent=2, sort_keys=True) + "\n"
    )


if __name__ == "__main__":
    print(schema(), end="")

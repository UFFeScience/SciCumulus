# SciCumulus

SciCumulus runs scientific workflows made of algebraic activities (Map, SplitMap,
Reduce, Filter, MRQuery), generates their activations from relations of tuples, runs
them in parallel and records their provenance in a relational database.

This branch reimplements SciCumulus in Python. **It is work in progress**: local mode
works; cluster and cloud mode do not exist yet. See [Status](#status).

- The original Java code is commit `f507250`.
- What changes, and why: [docs/MIGRATION.md](docs/MIGRATION.md).
- The original examples and `workflow_1`, with a README each: [examples/](examples/).

## Quick start (local mode)

You need [uv](https://docs.astral.sh/uv/), and Java 8 or newer on your `PATH` for the
examples' programs. From the repository root:

```bash
uv run scicumulus run examples/example_1/SciCumulus.xml
```

```bash
uv run scicumulus query examples/example_1/SciCumulus.xml "SELECT id, t2 FROM omod1act2"
```

Local mode needs no database server: provenance goes to an SQLite store in the
experiment directory (`exp/.scicumulus/`). Existing `SciCumulus.xml` files are read as
they are; `scicumulus convert` writes a cleaned copy and lists what it repaired.

| Command | What it does |
|---|---|
| `scicumulus run FILE` | Run a workflow on this machine, or resume it (`--cores`, `--exec-tag`, `--restart`, `--db`). |
| `scicumulus query FILE SQL` | Read-only SQL over the workflow's relations and the provenance catalog (`public.*`). |
| `scicumulus convert FILE` | Check a legacy file and write a repaired copy (`--check`, `--strict`, `-o`). |
| `scicumulus setup FILE` | Register a workflow in a provenance store in advance, or remove it (`--delete`). |

## Development

```bash
uv run pytest
```

```bash
uv run ruff check . && uv run mypy
```

Tests marked `java` run the examples' jar files and are skipped when no Java runtime is
found (`JAVA_HOME`, Homebrew's `openjdk`, or `java` on the `PATH`).

## Status

| Part | State |
|---|---|
| Reading, validating and converting `SciCumulus.xml` | done, tested on the six original files |
| Provenance catalog (original schema, Alembic migrations), SQLite store | done |
| Operators MAP, SPLIT_MAP, FILTER, REDUCE, MR_QUERY/SR_QUERY; activation generation | done |
| Local mode: DYN_FAF, STA_FAF, `max_failure` retries, `user_interaction`, resume | done |
| Examples 1–5 and `workflow_1` end to end, with integration tests | done |
| DYN_FTF / STA_FTF pipelining | not yet: runs as FAF, with a warning |
| Cluster mode (gRPC coordinator and workers, Docker Compose) | not yet |
| PostgreSQL store | not yet tested (the code targets it; tests come with testcontainers) |
| Redundancy and reliability (`redundancy`, `reliability`) | not yet: read, stored, not acted on |
| Cloud mode (provider interface) | not yet |
| Web interface | not yet |

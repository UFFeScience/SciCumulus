# SciCumulus

SciCumulus runs scientific workflows made of algebraic activities (Map, SplitMap,
Reduce, Filter, MRQuery), generates their activations from relations of tuples, runs
them in parallel and records their provenance in a relational database.

This branch reimplements SciCumulus in Python. **It is work in progress**: local mode
and cluster mode (a coordinator and workers over gRPC) work, with provenance in SQLite or
PostgreSQL; the Docker images and cloud mode do not exist yet. See [Status](#status).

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
| `scicumulus coordinator FILE` | Run a workflow on workers on other machines, or resume it (`--listen`, `--lease`, `--token`, `--exec-tag`, `--restart`, `--db`). |
| `scicumulus worker HOST:PORT` | Run activations for a coordinator until its execution is over (`--slots`, `--name`, `--token`). |
| `scicumulus query FILE SQL` | Read-only SQL over the workflow's relations and the provenance catalog (`public.*`). |
| `scicumulus convert FILE` | Check a legacy file and write a repaired copy (`--check`, `--strict`, `-o`). |
| `scicumulus setup FILE` | Register a workflow in a provenance store in advance, or remove it (`--delete`). |

## Cluster mode

One coordinator hands out activations; workers on any number of machines pull them over
gRPC and run them. Start the coordinator, then a worker on each machine:

```bash
uv run scicumulus coordinator examples/example_1/SciCumulus.xml --listen 0.0.0.0:50051
```

```bash
uv run scicumulus worker coordinator-host:50051 --slots 4
```

- The workflow and experiment directories must be on storage that every machine sees at the
  same path (NFS, for example), as in the original.
- A worker that stops calling the coordinator for `--lease` seconds (30 by default) is taken
  as lost: its activations go to other workers, and this does not count as a failure. A
  worker stopped with Ctrl-C or SIGTERM hands its activations back at once. If a worker is
  killed outright (SIGKILL, a crash), the commands it started are killed too.
- A restarted coordinator resumes the execution, and the workers that kept running join it
  again.
- `--token` (or `SCICUMULUS_TOKEN`) makes workers present a shared secret. The connection is
  not encrypted (no TLS yet), so keep the coordinator on a trusted network.
- The coordinator exits when the execution is over, with the exit status of `scicumulus run`.
- In a cluster, keep the provenance in PostgreSQL: `--db postgresql://USER@HOST/DATABASE`
  (or `SCICUMULUS_DB`), with the password in `PGPASSWORD` rather than in the URL, which other
  users can see in the process list. Only the coordinator connects to the database. The same
  `--db` works with `run`, `query` and `setup`.

## Development

```bash
uv run pytest
```

```bash
uv run ruff check . && uv run mypy
```

Tests marked `java` run the examples' jar files and are skipped when no Java runtime is
found (`JAVA_HOME`, Homebrew's `openjdk`, or `java` on the `PATH`).

Tests marked `postgres` run the provenance store, the engine, cluster mode and every example
on PostgreSQL 17, which [testcontainers](https://testcontainers.com/) starts in Docker; they
are skipped when Docker is not running. Leave them out with `uv run pytest -m "not postgres"`
(about half the time).

## Status

| Part | State |
|---|---|
| Reading, validating and converting `SciCumulus.xml` | done, tested on the six original files |
| Provenance catalog (original schema, Alembic migrations), SQLite store | done |
| Operators MAP, SPLIT_MAP, FILTER, REDUCE, MR_QUERY/SR_QUERY; activation generation | done |
| Local mode: DYN_FAF, STA_FAF, `max_failure` retries, `user_interaction`, resume | done |
| Examples 1–5 and `workflow_1` end to end, with integration tests | done |
| DYN_FTF / STA_FTF pipelining (MAP into MAP) | done, in local and cluster mode |
| Cluster mode: gRPC coordinator and pull-based workers, leases, heartbeats, lost and stopped workers | done; tested with one coordinator and two worker processes on one machine, not yet across machines |
| Docker images and Docker Compose | not yet |
| TLS between coordinator and workers | not yet (shared token only) |
| PostgreSQL store | done: the store, engine, cluster and example tests also run on PostgreSQL 17 (testcontainers) |
| Redundancy (`redundancy`: copies of slow activations) | done, in local and cluster mode |
| Reliability (`reliability`: machines with too many failures get no more work) | done in cluster mode; not applied in local mode, which has one machine |
| Fault tests: retries, killed workers and runs, a restarted coordinator | done, with real processes on one machine |
| Cloud mode (provider interface) | not yet |
| Web interface | not yet |

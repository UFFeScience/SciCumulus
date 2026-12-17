# SciCumulus

SciCumulus runs scientific workflows made of algebraic activities (Map, SplitMap,
Reduce, Filter, MRQuery), generates their activations from relations of tuples, runs
them in parallel and records their provenance in a relational database.

This branch reimplements SciCumulus in Python. Local mode, cluster mode (a coordinator and
workers over gRPC, also as Docker Compose) and cloud mode (workers on machines from a
provider) work, with provenance in SQLite or PostgreSQL, and every test passes. But it has
run only on one machine, never on a real AWS account (EC2 is simulated with
[moto](https://docs.getmoto.org/)), and its results have not been compared with the
original's. [docs/STATUS.md](docs/STATUS.md) says what is done, partial and left out, and
how fast it is. See also [Status](#status).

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
| `scicumulus worker HOST:PORT` | Run activations for a coordinator until its execution is over (`--slots`, `--name`, `--token`), or one execution after another (`--persistent`). |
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
  as lost: its activations go to other workers, and this does not count as a failure. The
  same happens to an activation that a live worker never received (the reply to its claim
  was lost): workers list what they hold in their heartbeats. A worker stopped with Ctrl-C
  or SIGTERM hands its activations back at once. If a worker is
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
- `scicumulus worker --persistent` keeps running: after an execution, or when the coordinator
  goes away, it waits for the next coordinator at the same address. Stopped while it waits
  (Ctrl-C, SIGTERM), it exits with status 0.

## Docker

One image holds SciCumulus and a Java runtime for the examples' programs. With Docker and
Docker Compose, from the repository root, build it:

```bash
docker compose build
```

and run `examples/example_1` on a cluster of PostgreSQL, a coordinator and two workers, each
in its own container:

```bash
docker compose up --exit-code-from coordinator
```

The command ends when the execution does, with the coordinator's exit status. The workers are
persistent, so the coordinator is the container that ends the run. The folder in
`SCICUMULUS_WORKDIR` (default `./examples`) is mounted at `/work` in every container, which
gives the workers the shared storage that cluster mode needs; outputs land in it. Settings
come from the environment or a `.env` file:

| Variable | Default | Meaning |
|---|---|---|
| `SCICUMULUS_WORKDIR` | `./examples` | Folder shared by every container at `/work` |
| `SCICUMULUS_WORKFLOW` | `example_1` | Workflow folder in it, with a `SciCumulus.xml` |
| `SCICUMULUS_EXEC_TAG` | the file's | Execution tag: running a tag again resumes it, a new one starts over |
| `SCICUMULUS_WORKERS`, `SCICUMULUS_SLOTS` | 2, 2 | Worker containers, and activations each runs at once |
| `SCICUMULUS_UID`, `SCICUMULUS_GID` | 1000 | User that writes in the shared folder (on Linux, set them to `id -u`, `id -g`) |
| `SCICUMULUS_TOKEN` | none | Shared secret between the coordinator and the workers |
| `SCICUMULUS_DB_PASSWORD` | `scicumulus` | Password of the PostgreSQL user |

The provenance stays in the `provenance` volume between runs. Query it, then remove the
containers and the volume:

```bash
docker compose run --rm coordinator query /work/example_1/SciCumulus.xml "SELECT id, t2 FROM omod1act2"
```

```bash
docker compose down -v
```

The image also runs a workflow on its own, in local mode:

```bash
docker run --rm -v "$PWD/examples:/work" scicumulus run /work/example_1/SciCumulus.xml
```

No port is published: workers on other machines can join only once you publish the
coordinator's port 50051 (set `SCICUMULUS_TOKEN` then, and keep it on a trusted network).
For programs other than Java, build an image `FROM scicumulus` that adds them; `docker
build --build-arg JAVA=false` leaves Java out.

## Cloud mode

Cloud mode starts the machines for you. Each runs a persistent worker; this machine runs the
coordinator. One command starts the machines, runs the workflow and stops them:

```bash
uv run scicumulus cloud run examples/example_1/SciCumulus.xml --provider docker --workers 2
```

The exit status is that of `scicumulus run`, and running the same command again resumes an
interrupted execution. Where the machines come from is a provider:

| Provider | Machines | Options (`-o KEY=VALUE`) |
|---|---|---|
| `static` | Machines you already have, over SSH; one worker per listed host | `hosts` (required, comma-separated; list a host twice for two workers), `ssh` (default `ssh`, e.g. `ssh -i KEY -l USER`), `command` (default `scicumulus`) |
| `docker` | Containers on a Docker engine (this one, or `DOCKER_HOST`), from the image of the [Docker](#docker) section | `image` (default `scicumulus:latest`), `network` |
| `aws` | EC2 instances, each starting its worker from its boot script | `region`, `image` (AMI), `key_name`, `subnet`, `security_group`, `user`, `command`, `boot_script` |

- **Shared storage.** As in cluster mode, every machine must see the workflow and experiment
  folders at the same paths. The docker provider mounts them into each container; with
  `static` and `aws` it is up to you (NFS or EFS, mounted by the AMI or a custom
  `boot_script`). The aws boot script checks that the folders exist before it starts the
  worker.
- **How many machines.** By default two, of the file's first `<vm>` type, each with as many
  slots as that type has cores: `--workers`, `--vm-type` and `--slots` change that, and the
  file's `max_vm_amount` is enforced. A different policy plugs in as a sizer (`--sizer`).
- **Reaching the coordinator.** The machines connect to the coordinator at `--advertise`
  (default: `host.docker.internal` for docker, else this machine's name), on the port of
  `--listen` (default `0.0.0.0:50051`). They make no inbound connections, so the security
  group that aws creates for a cluster has no inbound rule.
- **Token.** `cloud run` makes a new token for each run unless `--token` (or
  `SCICUMULUS_TOKEN`) gives one. The docker provider passes it in the containers' environment;
  aws, in the boot script (user data). Anyone who can inspect the containers or read the
  instance's user data can read it.
- **Cost.** A provider that costs money (aws) asks before starting machines; `--yes` skips
  the question. The machines stop when the run ends, unless `--keep`. A Ctrl-C stops them too.
  On aws, instances also terminate if shut down from inside.

To keep a cluster between executions, start its machines once, run coordinators as often as
you like, and stop it:

```bash
uv run scicumulus cloud up examples/example_1/SciCumulus.xml --provider docker --token SECRET
```

```bash
SCICUMULUS_TOKEN=SECRET uv run scicumulus coordinator examples/example_1/SciCumulus.xml
```

```bash
uv run scicumulus cloud status examples/example_1/SciCumulus.xml --provider docker
```

```bash
uv run scicumulus cloud down examples/example_1/SciCumulus.xml --provider docker
```

Machines belong to a cluster: `--cluster`, else the file's `cluster_name`, else the
workflow's tag. Give each provider command the same provider options. For aws, a run looks
like this (credentials and region come from the usual AWS chain: environment, profile or
instance role):

```bash
uv run scicumulus cloud run wf/SciCumulus.xml --provider aws -o image=ami-0123456789abcdef0 -o subnet=subnet-0123 --vm-type c7g.xlarge --workers 4 --advertise 10.0.1.5 --db postgresql://scicumulus@db/scicumulus
```

Within the repository `uv run` has the Docker SDK and boto3; elsewhere, install the `docker`
or `aws` extra (`pip install 'scicumulus[aws]'`). A provider or sizer of your own is a class
that implements `scicumulus.cloud.CloudProvider` or `VmSizer`, registered under the entry
point group `scicumulus.providers` or `scicumulus.sizers` of its package.

## Development

```bash
uv run pytest
```

```bash
uv run ruff check . && uv run mypy
```

Tests marked `java` run the examples' jar files and are skipped when no Java runtime is
found (`JAVA_HOME`, Homebrew's `openjdk`, or `java` on the `PATH`).

Tests marked `docker` build the image, run `docker-compose.yml` with two worker containers
and run `cloud run --provider docker` (about 30 s once the image is built); they are skipped
when Docker is not running. The aws provider is tested against [moto](https://docs.getmoto.org/),
which simulates EC2 in the test process: no account or network is needed.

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
| Cluster mode: gRPC coordinator and pull-based workers, leases, heartbeats, lost and stopped workers | done; tested with worker processes, and with worker containers (separate hosts on a Compose network), all on one machine; not yet across physical machines |
| Docker image and Docker Compose (PostgreSQL, coordinator, workers) | done, tested end to end |
| TLS between coordinator and workers | not yet (shared token only) |
| PostgreSQL store | done: the store, engine, cluster and example tests also run on PostgreSQL 17 (testcontainers) |
| Redundancy (`redundancy`: copies of slow activations) | done, in local and cluster mode |
| Reliability (`reliability`: machines with too many failures get no more work) | done in cluster mode; not applied in local mode, which has one machine |
| Fault tests: retries, killed workers and runs, a restarted coordinator | done, with real processes on one machine |
| Cloud mode: `cloud run/up/status/down`, provider and VM-sizing interfaces, plugins | done |
| Cloud providers | `static` (SSH) tested with SSH replaced by a local shell; `docker` tested end to end with real containers; `aws` tested only against moto, never on a real AWS account |
| VM sizing | a fixed sizer (machine count and type from the options or the file); GraspCC's sizing is not ported |
| Comparison with the original system (same inputs, same outputs) | not done: the original was never run alongside this version |
| Per-machine CPU benchmark (`emachine.mflopspersecond`) | not ported: the column stays empty |
| Speed | measured on one machine: about 190 short activations per second in local mode (SQLite), 260 with two workers; see [docs/STATUS.md](docs/STATUS.md#speed) |
| Web interface | not yet (a mockup exists) |

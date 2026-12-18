# SciCumulus

**Scientific workflows as algebra over relations.** Each activity of a SciCumulus workflow reads
a relation (a table of tuples) and writes one; its operator (Map, SplitMap, Reduce, Filter,
MRQuery) decides how the relation is split into *activations*, the units that run in parallel.
SciCumulus runs those activations on one machine, on a cluster or on machines from a cloud
provider, retries the ones that fail, and records every step as provenance you can query with
SQL while the workflow runs.

![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776ab)
![Provenance: SQLite or PostgreSQL](https://img.shields.io/badge/provenance-SQLite%20%7C%20PostgreSQL-336791)
![Interface: React + TypeScript](https://img.shields.io/badge/interface-React%20%2B%20TypeScript-149eca)
![Status: research software](https://img.shields.io/badge/status-research%20software-f2a600)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

![An execution in the web interface: 78 activations, two of which failed after five attempts](docs/images/ui-overview.png)

This branch is a **reimplementation in Python** of the original Java/MPJ SciCumulus (commit
`f507250`). It reads the original `SciCumulus.xml` files as they are, keeps the original
provenance schema, and runs the six original examples. Every test passes, but some parts have
been tried only on one machine. [Status](#status) and [docs/STATUS.md](docs/STATUS.md) say
plainly what is done, what is partial and what was left out.

## Contents

- [What it does](#what-it-does)
- [Quick start](#quick-start)
- [The web interface](#the-web-interface)
- [Writing a workflow](#writing-a-workflow)
- [Examples](#examples)
- [On more machines: cluster, Docker, cloud](#on-more-machines)
- [How it is built](#how-it-is-built)
- [Development](#development)
- [Status](#status)
- [Documentation](#documentation)
- [References](#references)
- [License](#license)

## What it does

| Operator | Activations | Each activation |
|---|---|---|
| `MAP` | one per input tuple | writes one output tuple |
| `SPLIT_MAP` | one per input tuple | may write many output tuples |
| `REDUCE` | one per group of tuples with the same values of the grouping fields | writes the group's result |
| `FILTER` | one per input tuple | keeps its tuple or drops it |
| `MR_QUERY`, `SR_QUERY` | none: the activity is an SQL query over the workflow's relations, run in the database | its result is the output relation |

- **Activations from data.** An activity's command is a template such as
  `java -jar %=WFDIR%/bin/Sleep.jar ID=%=ID% T2=%=T2%`; each activation gets its tuple's values,
  its own workspace folder, and optionally a copy of a template folder. Its output relation
  is read from the `ERelation.txt` it writes.
- **Execution models.** `DYN_FAF` and `STA_FAF` run each activity to the end before the next
  ("first activity first"); `DYN_FTF` and `STA_FTF` pipeline a MAP into the next MAP tuple by
  tuple. `DYN` hands out one activation at a time as slots free up; `STA` hands each free
  slot its share (activations ÷ slots) at once.
- **Failures.** A failed activation is retried up to `max_failure` times. Optional
  `redundancy` starts a copy of an attempt slower than the mean plus 2.33 standard deviations,
  and `reliability` stops giving work to a machine that fails too often.
- **Provenance.** The catalog keeps the original schema's tables and columns (`cworkflow`,
  `cactivity`, `crelation`, `eworkflow`, `eactivity`, `eactivation`, `ekeyspace`, `efile`,
  `emachine`), so the original queries still work. Each relation is a table you can query, and
  `ekeyspace` links every output tuple to the input tuples it came from. One table is new,
  `eactivation_attempt`, with one row per attempt.
- **Three places to run** from the same file: **local** (this machine, SQLite, no server),
  **cluster** (a coordinator and workers over gRPC, PostgreSQL; also as Docker Compose), and
  **cloud** (machines started by a provider: SSH hosts, Docker containers or AWS EC2).
- **A web interface** to watch executions, follow a tuple back to its inputs, compare two
  executions, query the provenance and edit workflows ([below](#the-web-interface)).

## Quick start

You need [uv](https://docs.astral.sh/uv/), which installs Python and SciCumulus on first use,
and Java 8 or newer on your `PATH`, because the examples' programs are jar files. Without
Java the examples' activations fail; the web interface shows each one's standard error. On
macOS, Homebrew's `openjdk` is not put on the `PATH` by itself:
`export PATH="$(brew --prefix openjdk)/bin:$PATH"`. Then, from the repository root:

```bash
uv run scicumulus run examples/example_1/SciCumulus.xml
```

```bash
uv run scicumulus query examples/example_1/SciCumulus.xml "SELECT id, t2 FROM omod1act2"
```

Local mode needs no database server: provenance goes to an SQLite store in the experiment
folder (`exp/.scicumulus/`). Running the same command again resumes the execution named in
the file; `--exec-tag NAME` starts another one and `--restart` starts it over.

To open the web interface, build its pages once (this needs [Node.js](https://nodejs.org/);
tested with Node 26), then serve the examples:

```bash
cd ui && npm ci && npm run build && cd ..
```

```bash
uv run scicumulus ui examples --open
```

The Docker image already has the pages built (see [Docker](#docker)).

| Command | What it does |
|---|---|
| `scicumulus run FILE` | Run a workflow on this machine, or resume it (`--cores`, `--exec-tag`, `--restart`, `--db`). |
| `scicumulus coordinator FILE` | Run a workflow on workers on other machines, or resume it (`--listen`, `--lease`, `--token`, `--exec-tag`, `--restart`, `--db`). |
| `scicumulus worker HOST:PORT` | Run activations for a coordinator until its execution is over (`--slots`, `--name`, `--token`), or one execution after another (`--persistent`). |
| `scicumulus cloud run FILE` | Start machines from a provider, run the workflow on them, stop them (`--provider`, `--workers`, `-o KEY=VALUE`). |
| `scicumulus query FILE SQL` | Read-only SQL over the workflow's relations and the provenance catalog (`public.*`). |
| `scicumulus ui [PATHS]` | Serve the web interface for the workflows found in `PATHS` (`--host`, `--port`, `--db`, `--read-only`). |
| `scicumulus convert FILE` | Check a legacy file and write a repaired copy (`--check`, `--strict`, `-o`). |
| `scicumulus setup FILE` | Register a workflow in a provenance store in advance, or remove it (`--delete`). |

## The web interface

`scicumulus ui` serves a web interface for the workflows in the folders you give it. It reads
the same provenance stores the commands write, and updates while an execution runs.

| | |
|---|---|
| ![Timeline of attempts per worker slot, failed attempts in red](docs/images/ui-timeline.png) | ![Two executions compared, with the tuples only one of them has and why](docs/images/ui-compare.png) |
| **Timeline.** Every attempt on its worker slot; failed attempts in red with a cross, slow ones outlined. Click one for its details. | **Compare.** Two executions of a workflow: time per phase, activation times, and output tuples matched on the input lines they come from, with the reason one is missing. |
| ![A relation with field histograms and a note about missing outputs](docs/images/ui-relations.png) | ![The workflow editor: a graph of activities and a form for the selected one](docs/images/ui-editor.png) |
| **Relations.** Filter and sort any relation, see each field's distribution, download CSV, and follow a tuple back to the input files ("where from?"). | **Editor.** Add and connect activities, insert `%=FIELD%` tags, and save `SciCumulus.xml` in the original format; every change is checked as `scicumulus run` would read it. |

There are also pages for each activation (its attempts, command as run, standard output and
error, workspace files) and a SQL page with saved queries over the original schema. The charts
of the overview, compare and SQL pages also show as tables, and a state is never shown by
color alone: a failed attempt carries a cross and a label.

- **It listens on 127.0.0.1 only**, unless `--host` says otherwise. Whoever can reach it can
  save workflow files and start executions, whose commands run as you. `--read-only` turns both
  off and leaves only the provenance to look at.
- **It never writes provenance itself.** Runs started from the interface are the same
  `scicumulus run`, `coordinator` or `cloud run` commands, and Stop sends them SIGTERM.
- **Its SQL is read-only**, one statement at a time, with a 10-second limit and at most 10,000
  rows.
- **Passwords in workflow files are hidden** in what it shows.

## Writing a workflow

A workflow is a `SciCumulus.xml` file. The original files are read as they are, and
`scicumulus convert` lists what it repairs in them. This one is a shorter version of the
browser tests' demo ([ui/e2e/demo](ui/e2e/demo/SciCumulus.xml)): two MAP activities that run
shell commands.

```xml
<SciCumulus>
  <environment type="LOCAL" />
  <constraint workflow_exectag="demo-a" cores="4" />
  <workspace workflow_dir="." />
  <conceptualWorkflow tag="demo" description="Two MAP activities in shell">
    <activity tag="act1" type="MAP"
              activation="printf 'ID;T2\n%s;%s\n' %=ID% $((%=T2% * 2)) &gt; ERelation.txt">
      <relation reltype="Input" name="IAct1" />
      <relation reltype="Output" name="OAct1" />
      <field name="ID" type="float" input="IAct1" output="OAct1" decimalplaces="0" />
      <field name="T1" type="float" input="IAct1" decimalplaces="0" />
      <field name="T2" type="float" input="IAct1" output="OAct1" decimalplaces="0" />
    </activity>
    <activity tag="act2" type="MAP"
              activation="printf 'ID;T2\n%s;%s\n' %=ID% $((%=T2% * 2)) &gt; ERelation.txt">
      <relation reltype="Input" name="IAct2" dependency="act1" />
      <relation reltype="Output" name="OAct2" />
      <field name="ID" type="float" input="IAct2" output="OAct2" decimalplaces="0" />
      <field name="T2" type="float" input="IAct2" output="OAct2" decimalplaces="0" />
    </activity>
  </conceptualWorkflow>
  <executionWorkflow tag="demo" execmodel="DYN_FAF" expdir="%=WFDIR%/exp" max_failure="2">
    <relation name="IAct1" filename="input.dataset" />
  </executionWorkflow>
</SciCumulus>
```

- `exp/input.dataset` holds the first relation, `;`-separated with a header line (`ID;T1;T2`).
- `act2` reads `act1`'s output (`dependency="act1"`), so it gets `act1`'s output fields.
- Each activation runs in its own folder, `exp/<activity>/<n>/`, and writes its output tuple
  to `ERelation.txt` there.

The [original guides](docs/original/) describe every element; [docs/MIGRATION.md](docs/MIGRATION.md)
lists what this version reads differently.

## Examples

The original examples, each with its original file, programs and dataset, and a README.
Each runs with one command, for example `uv run scicumulus run examples/example_3/SciCumulus.xml`.

| Example | Operators | What it shows |
|---|---|---|
| [example_1](examples/example_1/README.md) | MAP → MAP | one activation per tuple, a dependent relation |
| [example_2](examples/example_2/README.md) | SPLIT_MAP → MAP | one tuple becomes ten |
| [example_3](examples/example_3/README.md) | FILTER → MAP | tuples dropped by a program |
| [example_4](examples/example_4/README.md) | MR_QUERY → MAP | an activity that is an SQL query |
| [example_5](examples/example_5/README.md) | REDUCE → MAP | groups of tuples, `.hfrag` files |
| [workflow_1](examples/workflow_1/README.md) | MAP → MAP | a template folder, `max_failure`, a program that can fail |

## On more machines

### Cluster mode

One coordinator hands out activations; workers on any number of machines pull them over gRPC
and run them. Start the coordinator, then a worker on each machine:

```bash
uv run scicumulus coordinator examples/example_1/SciCumulus.xml --listen 0.0.0.0:50051
```

```bash
uv run scicumulus worker coordinator-host:50051 --slots 4
```

- **Shared storage.** The workflow and experiment folders must be at the same path on every
  machine (NFS, for example), as in the original.
- **Lost workers.** A worker that stops calling the coordinator for `--lease` seconds (30 by
  default) is taken as lost: its activations go to other workers, and this does not count as
  a failure. The same happens to an activation whose claim reply never reached its worker:
  workers list what they hold in their heartbeats. A worker stopped with Ctrl-C or SIGTERM
  hands its activations back at once; one killed outright (SIGKILL, a crash) takes the
  commands it started with it.
- **Restarts.** A restarted coordinator resumes the execution, and the workers that kept
  running join it again. `scicumulus worker --persistent` keeps running after an execution and
  waits for the next coordinator at the same address.
- **Security.** `--token` (or `SCICUMULUS_TOKEN`) makes workers present a shared secret. The
  connection is not encrypted (no TLS yet), so keep the coordinator on a trusted network.
- **Database.** In a cluster, keep the provenance in PostgreSQL:
  `--db postgresql://USER@HOST/DATABASE` (or `SCICUMULUS_DB`), with the password in
  `PGPASSWORD` rather than in the URL, which other users can see in the process list. Only the
  coordinator connects to the database.
- The coordinator exits when the execution is over, with the exit status of `scicumulus run`:
  0 when every activation finished, 3 when some ended with an error.

### Docker

One image holds SciCumulus, the web interface and a Java runtime for the examples' programs.
Build it, then run `examples/example_1` on PostgreSQL, a coordinator and two workers, each in
its own container:

```bash
docker compose build
```

```bash
docker compose up --exit-code-from coordinator
```

The command ends when the execution does, with the coordinator's exit status. The folder in
`SCICUMULUS_WORKDIR` (default `./examples`) is mounted at `/work` in every container, which
gives the workers the shared storage they need; outputs land in it. To look at the results in
the web interface, at http://127.0.0.1:8000:

```bash
docker compose --profile ui up ui
```

<details>
<summary>Settings, queries and other ways to use the image</summary>

Settings come from the environment or a `.env` file:

| Variable | Default | Meaning |
|---|---|---|
| `SCICUMULUS_WORKDIR` | `./examples` | Folder shared by every container at `/work` |
| `SCICUMULUS_WORKFLOW` | `example_1` | Workflow folder in it, with a `SciCumulus.xml` |
| `SCICUMULUS_EXEC_TAG` | the file's | Execution tag: running a tag again resumes it, a new one starts over |
| `SCICUMULUS_WORKERS`, `SCICUMULUS_SLOTS` | 2, 2 | Worker containers, and activations each runs at once |
| `SCICUMULUS_UID`, `SCICUMULUS_GID` | 1000 | User that writes in the shared folder (on Linux, set them to `id -u`, `id -g`) |
| `SCICUMULUS_TOKEN` | none | Shared secret between the coordinator and the workers |
| `SCICUMULUS_DB_PASSWORD` | `scicumulus` | Password of the PostgreSQL user |
| `SCICUMULUS_UI_PORT` | 8000 | Port of the web interface, published on 127.0.0.1 only |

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

No port is published for the coordinator: workers on other machines can join only once you
publish port 50051 (set `SCICUMULUS_TOKEN` then, and keep it on a trusted network). For
programs other than Java, build an image `FROM scicumulus` that adds them; `docker build
--build-arg JAVA=false` leaves Java out.

</details>

### Cloud mode

Cloud mode starts the machines for you. Each runs a persistent worker, and this machine runs
the coordinator. One command starts the machines, runs the workflow and stops them:

```bash
uv run scicumulus cloud run examples/example_1/SciCumulus.xml --provider docker --workers 2
```

| Provider | Machines | Tested |
|---|---|---|
| `static` | machines you already have, over SSH | with SSH replaced by a local shell |
| `docker` | containers on a Docker engine, from the image above | end to end, with real containers |
| `aws` | EC2 instances, each starting its worker from its boot script | only against [moto](https://docs.getmoto.org/), never on a real AWS account |

<details>
<summary>Provider options, storage, sizing, tokens and cost</summary>

| Provider | Options (`-o KEY=VALUE`) |
|---|---|
| `static` | `hosts` (required, comma-separated; list a host twice for two workers), `ssh` (default `ssh`, e.g. `ssh -i KEY -l USER`), `command` (default `scicumulus`) |
| `docker` | `image` (default `scicumulus:latest`), `network`; the engine is this one or `DOCKER_HOST` |
| `aws` | `region`, `image` (AMI), `key_name`, `subnet`, `security_group`, `user`, `command`, `boot_script` |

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
- **Cost.** A provider that costs money (aws) asks before starting machines; `--yes` skips the
  question. The machines stop when the run ends, unless `--keep`. A Ctrl-C stops them too. On
  aws, instances also terminate if shut down from inside.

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

Machines belong to a cluster: `--cluster`, else the file's `cluster_name`, else the workflow's
tag. Give each provider command the same provider options. For aws, a run looks like this
(credentials and region come from the usual AWS chain: environment, profile or instance role):

```bash
uv run scicumulus cloud run wf/SciCumulus.xml --provider aws -o image=ami-0123456789abcdef0 -o subnet=subnet-0123 --vm-type c7g.xlarge --workers 4 --advertise 10.0.1.5 --db postgresql://scicumulus@db/scicumulus
```

Within the repository `uv run` has the Docker SDK and boto3; elsewhere, install the `docker`
or `aws` extra (`pip install 'scicumulus[aws]'`). A provider or sizer of your own is a class
that implements `scicumulus.cloud.CloudProvider` or `VmSizer`, registered under the entry
point group `scicumulus.providers` or `scicumulus.sizers` of its package.

</details>

## How it is built

```mermaid
flowchart LR
    xml["SciCumulus.xml"] --> spec["spec: read, repair, validate"]
    spec --> coord["Coordinator: plans activations, hands them out, records results"]
    coord -->|"local mode: threads"| slots["slots on this machine"]
    coord <-->|"gRPC: claim, heartbeat, result"| workers["workers on other machines"]
    provider["cloud provider: static, docker, aws"] -.->|starts| workers
    slots --> runner["runner: workspace, command, extract ERelation.txt"]
    workers --> runner
    coord --> store[("provenance: SQLite or PostgreSQL")]
    ui["scicumulus ui: FastAPI + React"] -->|read-only| store
    ui -.->|"starts the same commands"| coord
```

| Package | What is in it |
|---|---|
| `scicumulus.spec`, `scicumulus.model` | reading, repairing, validating and writing `SciCumulus.xml` |
| `scicumulus.engine` | activation planning per operator, the coordinator, local mode, MR/SR queries |
| `scicumulus.runner` | one activation: workspace, template, command, extraction |
| `scicumulus.rpc` | the gRPC protocol (`rpc/v1/coordinator.proto`), the coordinator's server and the worker |
| `scicumulus.provenance` | the catalog and relation tables (SQLAlchemy Core, Alembic migrations) |
| `scicumulus.cloud` | `CloudProvider` and `VmSizer`, the three providers, `cloud run/up/status/down` |
| `scicumulus.web` | the JSON API behind the interface (FastAPI) |
| `ui/` | the interface (React, TypeScript, Vite, Observable Plot, React Flow, CodeMirror) |

## Development

```bash
uv run pytest
```

```bash
uv run ruff check . && uv run mypy
```

```bash
cd ui && npm test && npm run e2e
```

- **Test markers.** Tests marked `java` run the examples' jar files and are skipped without a
  Java runtime (`JAVA_HOME`, Homebrew's `openjdk`, or `java` on the `PATH`). Tests marked
  `postgres` run the store, the engine, cluster mode, every example and the API on PostgreSQL
  17, which [Testcontainers](https://testcontainers.com/) starts in Docker; tests marked
  `docker` build the image and run the Compose cluster and the docker provider. Both are
  skipped when Docker is not running; leave them out with `uv run pytest -m "not postgres and
  not docker"`.
- **The interface.** `npm test` runs the Vitest unit tests. `npm run e2e` runs Playwright
  against `scicumulus ui` on a copy of [ui/e2e/demo](ui/e2e/demo) with two executions, in the
  installed Google Chrome (`E2E_BROWSER=chromium` uses Playwright's own build). `npm run dev`
  serves the pages with hot reload and sends `/api` to `scicumulus ui` on port 8000.
- **API types.** The TypeScript types come from the API's OpenAPI schema. After changing the
  API, run `uv run python -m scicumulus.web.openapi > ui/openapi.json` and `npm run types` in
  `ui/`; a test fails while `ui/openapi.json` is out of date.
- **Speed.** [scripts/benchmark.py](scripts/benchmark.py) measures the engine's cost per
  activation; [docs/STATUS.md](docs/STATUS.md#speed) has the numbers.

## Status

| Part | State |
|---|---|
| Reading, validating and converting `SciCumulus.xml` | done, tested on the six original files |
| Operators MAP, SPLIT_MAP, FILTER, REDUCE, MR_QUERY/SR_QUERY; activation generation | done |
| Local mode: DYN/STA FAF and FTF, `max_failure` retries, `user_interaction`, resume | done |
| Examples 1–5 and `workflow_1` end to end, with integration tests | done |
| Provenance: original catalog (Alembic migrations), SQLite and PostgreSQL stores | done; the store, engine, cluster and example tests also run on PostgreSQL 17 |
| Cluster mode: gRPC coordinator, pull-based workers, leases, heartbeats, lost and stopped workers | done; tested with worker processes and worker containers on one machine, not yet across physical machines |
| Redundancy and reliability | done; reliability is not applied in local mode, which has one machine |
| Fault tests: retries, killed workers and runs, a restarted coordinator | done, with real processes on one machine |
| Docker image and Docker Compose | done, tested end to end |
| Cloud mode: provider and VM-sizing interfaces, `static`, `docker`, `aws` | done; `aws` tested only against moto, never on a real AWS account |
| Web interface and its JSON API | done; API tests on SQLite and PostgreSQL, Vitest, and Playwright in Chrome; not tried in Firefox or Safari; no user accounts, meant for one person on their own machine |
| TLS between coordinator and workers | not yet (shared token only) |
| Comparison with the original system (same inputs, same outputs) | not done: the original was never run alongside this version |
| GraspCC VM sizing, the per-machine CPU benchmark, SCQP, SciPhy | not ported |

[docs/STATUS.md](docs/STATUS.md) has the evidence for each line, what was never tried, and
what is left.

## Documentation

- [docs/STATUS.md](docs/STATUS.md): what is done, partial and left out, and how fast it is.
- [docs/MIGRATION.md](docs/MIGRATION.md): what changed from the original and why, module by
  module, including the schema changes.
- [examples/README.md](examples/README.md): running the examples and reading their results.
- [docs/original/](docs/original/): the original installation, configuration and execution
  guides and the per-operator examples (PDF).
- The original Java code is commit `f507250` of this repository.

## References

The algebra, the engine and SciCumulus were described in these papers:

- Daniel de Oliveira, Eduardo Ogasawara, Fernanda Baião, Marta Mattoso. *SciCumulus: A
  Lightweight Cloud Middleware to Explore Many Task Computing Paradigm in Scientific
  Workflows.* 2010 IEEE 3rd International Conference on Cloud Computing (CLOUD), pp. 378–385,
  2010. [doi:10.1109/CLOUD.2010.64](https://doi.org/10.1109/CLOUD.2010.64)
- Eduardo Ogasawara, Jonas Dias, Daniel de Oliveira, Fábio Porto, Patrick Valduriez, Marta
  Mattoso. *An Algebraic Approach for Data-Centric Scientific Workflows.* Proceedings of the
  VLDB Endowment 4(12), pp. 1328–1339, 2011.
  [doi:10.14778/3402755.3402766](https://doi.org/10.14778/3402755.3402766)
- Eduardo Ogasawara, Jonas Dias, Vitor Silva, Fernando Chirigati, Daniel de Oliveira, Fabio
  Porto, Patrick Valduriez, Marta Mattoso. *Chiron: a parallel engine for algebraic scientific
  workflows.* Concurrency and Computation: Practice and Experience 25(16), pp. 2327–2341, 2013.
  [doi:10.1002/cpe.3032](https://doi.org/10.1002/cpe.3032)

## License

SciCumulus is released under the [MIT License](LICENSE). If you use it in research, please
cite the papers [above](#references).

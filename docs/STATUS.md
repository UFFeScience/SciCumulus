# Status report

This report covers the Python rewrite on branch `python-rewrite` as of 2026-12-17. It checks the
rewrite against the task it was written for. It sorts each requirement into done,
partial or left out, says how each was checked, and lists what was never tried.

## In short

- **Done and tested.**
  - The engine: the operators, activation generation, the DYN/STA FAF and FTF execution
    models, `max_failure` retries, redundancy, reliability, resume, and provenance in the
    original schema's terms.
  - Local mode and cluster mode, with gRPC and with Docker Compose.
  - Cloud mode's provider and VM-sizing interfaces, with three providers.
  - The six original examples.
  - Reading and converting `SciCumulus.xml`.
  - The SQLite and PostgreSQL stores.
- **Partial.**
  - Multi-machine operation was tested only with processes and containers on one machine.
  - The `aws` provider was tested only against a simulated EC2 (moto).
  - The `static` provider was tested only with SSH replaced by a local shell.
  - There is no TLS: coordinator and workers share a token, unencrypted.
  - `reliability` is not applied in local mode.
- **Left out.**
  - The comparison with the original system: step 13 of the plan was skipped at the
    author's request.
  - The original's per-machine CPU benchmark.
  - Constrained activations, `SLICED_MAP`, `EVALUATE` and Windows.
  - GraspCC, SCQP and SciPhy, which were out of scope.
  - The web interface: only a mockup exists.

## How it was checked

- **Tests.** 317 tests, all passing and none skipped, on the final commit. They ran on an
  Apple M4 Pro (12 cores, 48 GB) with:
  - macOS 26.6.2 and Python 3.14.4;
  - Homebrew's OpenJDK 27 for the examples' Java programs;
  - Docker Desktop (engine 29.9.3) for PostgreSQL 17 through testcontainers, the image, the
    Compose cluster and the docker provider.
- **Static checks.** ruff and `mypy --strict` on the `scicumulus` package report nothing.
- **Commits.** Each step ended with the whole suite passing. For this report the suite was
  run again only on the final commit; older commits were not re-checked.
- **Never tried:**
  - Linux as the host system. Linux ran only inside the Docker image (Debian, in Docker
    Desktop's virtual machine).
  - Machines on a real network.
  - A real AWS account.
  - Windows.
  - Python 3.12 and 3.13, which `pyproject.toml` allows.
  - More than 10,000 activations in one execution, and runs longer than a few minutes.

## Against the task

| Requirement | State | Evidence and limits |
|---|---|---|
| Keep the execution semantics: operators, activation generation, execution models, `max_failure`, provenance | done | Unit tests per operator (`test_runner`, `test_planning`, `test_query`), the scheduler (`test_scheduler`, `test_pipeline`), and the examples end to end. Deliberate changes are numbered in [MIGRATION.md](MIGRATION.md#behaviour-that-changes-on-purpose). |
| No obsolete dependencies, nothing installed by hand | done | Everything comes from PyPI and is locked in `uv.lock`; the runtime packages were on their newest releases on this date. The examples' programs are the original Java jars, so running them needs a Java runtime (8 or newer); the Docker image includes one. |
| Local mode: one machine, no cluster, no cloud account, no database server | done | SQLite in the experiment folder. |
| Cluster mode (Docker Compose) | done; tested on one machine | `test_cluster`, `test_faults` (processes), `test_compose` (one coordinator and two worker containers). |
| Cloud mode behind an interface | done; `aws` untested on real AWS | `CloudProvider`, `VmSizer`, providers `static`, `docker`, `aws`, plugins through entry points. |
| One command to build, one to start | done | `docker compose build`, `docker compose up --exit-code-from coordinator`; locally, `uv run scicumulus run FILE` installs and runs. |
| Coordinator and workers over gRPC | done | Local mode does not use gRPC: see the changes from the plan below. |
| Provenance behind one interface; PostgreSQL in cluster and cloud mode, an embedded database locally; schema concepts kept and changes documented | done | The tables, columns and statuses of the original catalog are kept; a test compares them with the original SQL; changes are in [MIGRATION.md](MIGRATION.md#schema-changes). |
| Read SciCumulus.xml as it is, or convert it | done | All six original files are read unchanged, with repairs reported; `scicumulus convert` writes a cleaned copy. Example 4 uses the original's other copy of its dataset, the one with the `F` column. |
| Docker images and docker-compose.yml | done | One image (630 MB with Java, 349 MB without). |
| Examples 1–5 and workflow_1, one command each, with a README | done | `examples/*/README.md`. |
| Unit tests for each operator, the XML parser, activation generation | done | 285 unit tests. |
| Integration tests of every example in local mode, checking output relations and provenance; Testcontainers for PostgreSQL | done | `test_examples`: 19 tests, 9 of them on PostgreSQL 17. |
| A multi-node test, 1 coordinator and at least 2 workers | done, on one machine | Worker processes, and worker containers on a Compose network. |
| Fault tests: retries up to `max_failure`; a dead worker does not hang the workflow | done | Killed workers (SIGKILL), lost leases, a restarted coordinator, a killed local run, lost claim replies. |
| Compare with the original: same inputs, same outputs | **not done** | Step 13 of the plan (the original jars on Java 8 and an old PostgreSQL, in containers) was skipped. The examples' expected outputs come from running their original programs under the new engine and from reading the original code, not from running the original engine. |
| Report honestly; no "complete" or "production-ready" in the README unless every test passes | this report | The README uses neither word. |
| Future work: SCQP, SciPhy, a pluggable VM-sizing interface instead of GraspCC | interface done | `VmSizer`; its `SizingRequest` carries the provenance store, as GraspCC used past executions. |

## Speed

The engine's cost per activation was measured with
[`scripts/benchmark.py`](../scripts/benchmark.py). The workflow has 10,000 activations, each
writing a one-line relation, so almost all the time is the engine's own. The machine is the
one above. Every run used `caffeinate`, so the Mac could not sleep during it.

| Run (10,000 activations) | Time | Activations per second |
|---|---|---|
| The commands alone, 8 at a time, no SciCumulus | 9.8 s | 1,022 |
| Local mode, 8 slots, SQLite | 52.9 s | 189 |
| A coordinator and 2 workers of 4 slots, same machine, SQLite | 38.0 s | 263 |
| Local mode, 8 slots, PostgreSQL 17 in Docker Desktop | 116.8 s | 86 |

- **Cost per activation.** With SQLite the engine adds about 4.3 ms per activation, beyond the
  command itself. Almost all of it is in the coordinator, which handles one activation at a
  time and records each one in its own transactions. Adding slots or workers does not raise
  this limit.
- **Cluster mode was faster than local mode** on this machine. Its workers run the commands
  in their own processes, while local mode runs them from threads in the coordinator's
  process.
- **PostgreSQL** added about 11 ms per activation. The database ran in Docker Desktop's
  virtual machine, so each round trip crossed a virtual network. A database on the same Linux
  host or the same network was not measured.
- **What it means in practice.** These rates matter only when activations are short. The
  coordinator must hand out slots ÷ (activation length in seconds) activations per second.
  For example, 64 slots running 10-second activations need about 6 per second. This is
  arithmetic, not a measurement.
- **The original's speed** was not measured, because the original was not run.

Rerun the measurements from the repository root:

```bash
uv run python scripts/benchmark.py
```

The script also takes `--workers 2 --slots 4`, `--db postgresql://…` and `--bare`.

## Found and fixed while writing this report

The first cluster measurement hung: 2 of 10,000 activations stayed RUNNING forever.

- **Cause.** The Mac slept in the middle of the run with calls in flight. When it woke, two
  workers' `Claim` calls had passed their deadline, so the workers retried them. The
  coordinator had still answered the original calls, handing out one activation each, but
  those replies went nowhere. The workers stayed alive and kept their leases, so nothing
  handed the activations back. Any lost `Claim` reply does the same: a stalled coordinator, a
  paused virtual machine, a dropped connection.
- **Fix.**
  - Workers list the activations they hold in their heartbeats, until the coordinator has
    each result.
  - The coordinator hands back an activation that a live worker has not listed a lease after
    it was handed out. It is recorded as `lost`, not as a failure.
  - A `Claim` whose caller has already given up gets no work.
- **Tests.** `test_activations_whose_claim_reply_was_lost_are_handed_out_again` hangs without
  the fix. `test_activations_longer_than_the_lease_stay_with_their_worker` checks the
  opposite case: an activation that runs longer than the lease stays with its worker.

The full suite also caught a test that depended on timing: two persistent workers serving two
short executions. A waiting worker retries every few seconds, so one worker can finish a short
execution alone. The test now checks that the same two workers served both executions, rather
than that both joined each one.

## Changes from the approved plan

- **Python 3.14 instead of Java 21,** at the author's request, so SQLite replaces H2 as the
  embedded database.
- **Local mode does not use gRPC.** The plan said gRPC over the loopback address. Local mode
  instead runs the coordinator and its slots in one process: threads call the coordinator
  directly, and each runs its command in a subprocess. Both modes use the same coordinator
  code, and a test checks that cluster mode gives the same relations as local mode.
- **Step 13, the comparison with the original, was skipped** at the author's request.
- **Added beyond the plan:**
  - persistent workers (`--persistent`);
  - `scicumulus cloud up/status/down`;
  - a guard process that kills a dead worker's commands;
  - the benchmark script.

## What is left

In rough order of what would most raise confidence:

1. **Compare with the original** (step 13): run the original jars of `f507250` on Java 8 and
   an old PostgreSQL in containers, then compare the output relations. MPJ or the old
   database driver may not run there.
2. **Run cluster mode on separate machines,** with shared storage, and run cloud mode once on
   a real AWS account. That needs an AMI with SciCumulus installed and EFS for the folders.
3. **Add TLS** between the coordinator and the workers.
4. **Speed up the coordinator,** if workflows with many short activations matter: batch the
   provenance writes and the claims.
5. **Port the per-machine CPU benchmark,** to fill `emachine.mflopspersecond`.
6. **Port GraspCC** as a `VmSizer`; also SCQP and the SciPhy workflow.
7. **Build the web interface** (the two UI steps after this one); a mockup exists.

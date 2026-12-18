# Migrating SciCumulus from Java/MPJ to Python

This document records how the original SciCumulus (Java 7, MPJ Express, PostgreSQL)
is being reimplemented in Python, what was kept, what changed and why. It was updated at
every step of the migration. What is done, partial and left out, and how it was checked, is in
[STATUS.md](STATUS.md).

## Where the original code is

The original code is commit `f507250` of this repository. Commit `8381f83`
("Refactoring") replaced it with an unrelated ~130-line placeholder, which this
branch removes. Read the original with `git show f507250:<path>` or
`git archive f507250`; nothing in this branch depends on it at run time.

## What was restored from f507250, and how

| Original | Here | Notes |
|---|---|---|
| `Examples/example_1.zip` … `example_5.zip` | `examples/example_1` … `example_5` | Unpacked. `SciCumulus.xml`, the jars and the datasets are byte-for-byte the originals. |
| `Examples/example_4.zip`: `exp/Input (Cópia em conflito … 2015-03-11).dataset` and `exp/Input.dataset` | `examples/example_4/exp/Input.dataset` and `examples/example_4/exp/Input-without-F.dataset` | The conflict copy is the only dataset with the `F` column that example 4 declares and its query (`WHERE F>0`) needs, so it is now `Input.dataset`, the file the XML names. The shipped `Input.dataset` lacks `F`, so example 4 could not run as shipped (the original's `COPY` failed too); it is kept as `Input-without-F.dataset`. The XML is unchanged. |
| The same kind of conflict copy in examples 2, 3 and 5 | not restored | Identical to `Input.dataset` apart from a trailing blank line. |
| `workflows/workflow_1/SciCumulus.xml`, `bin/Sleep.jar`, `exp/Input.dataset`, `template/experiment.cmd` | `examples/workflow_1/` | Unchanged. |
| `workflows/workflow_1/SciCumulus-cloud.xml` | not restored | It contains cloud credentials and passwords. They remain readable in the public history of this repository; if they were ever valid, they should be revoked. |
| `workflows/workflow_1/execute_node_*.sh`, `machines.conf`, `restore.sh`, `upload*.sh` | not restored | MPJ start scripts and `scp` uploads to fixed EC2 hosts; replaced by the `scicumulus` command and `docker-compose.yml`. |
| `database/frigga-chiron.sql`, `database/frigga-postgres.sql` | `legacy/database/` | Reference only: the schema is now created by migrations. |
| `Examples/*-example.pdf`, `Documentation/*.pdf` | `docs/original/` | The original operator walkthroughs and the installation, configuration and execution guides. |
| `workflows/sciphy`, `programs/`, `maven/`, the Java modules | not restored | SciPhy, SCQP and GraspCC are out of scope (see Future work). |

## Mapping of the original modules (filled in step by step)

| Original | Python |
|---|---|
| `chiron.XMLReader`, `chiron.setup.Reader` | `scicumulus.spec` (reader, validation, writer) and `scicumulus.model` |
| `SciCumulusSetup` (`chiron.setup`): catalog, relation tables; `setup -i` / `-d` | `scicumulus.provenance.ProvenanceStore.register_workflow` / `delete_workflow`; `scicumulus setup [--delete]` |
| `SciCumulusCore` (`chiron`): `EWorkflow.iterateExecution`, `EProvenance` (claims, failures, resume) | `scicumulus.engine.coordinator` (states, claims, results) and `scicumulus.engine.records` (the SQL) |
| `Chiron`, `EBody`, `EHead` (threads per core) on one machine | `scicumulus.engine.local.run_local`; `scicumulus run` |
| `CActivation.generateActivations` per operator | `scicumulus.engine.planning`; MR_QUERY/SR_QUERY in `scicumulus.engine.query` |
| `EActivation` instrument / execute / extract | `scicumulus.runner` |
| `EListener` and MPI messages between ranks | `scicumulus.rpc`: the protocol (`rpc/v1/coordinator.proto`), the coordinator's server (`rpc.server`) and the worker (`rpc.worker`); `scicumulus coordinator`, `scicumulus worker` |
| `EProvenance.evaluateRunningActivations` (redundancy), `EMachine.computeReliability` / `EHead.isReliable` | `Coordinator.copy_slow_activations`; `CoordinatorService.check_reliability` |
| `VSDatabase` `M_DB` / `M_Query`, PL/pgSQL `f_*` | `scicumulus.provenance` (SQLAlchemy Core, SQLite or PostgreSQL) |
| MPJ ranks, `machines.conf` | a coordinator and pull-based workers with leases and heartbeats |
| `SciCumulusStarter` (AWS, s3fs, GraspCC) | `scicumulus.cloud`: the `CloudProvider` and `VmSizer` interfaces, the `static`, `docker` and `aws` providers and the `fixed` sizer; `scicumulus cloud run/up/status/down` |
| none (provenance was read with SQL clients) | `scicumulus.web` (JSON API) and `ui/` (React pages); `scicumulus ui` |

## Behaviour that changes on purpose

Each change keeps the original meaning where the original worked. A change is *planned*
until the step that implements it, which adds a test for it.

1. **Every operator fails like Map** *(implemented: `scicumulus.runner`,
   `scicumulus.engine.coordinator`)*. The original's Filter, Reduce and SplitMap caught their extraction
   errors and finished the activation with no output; now a missing, empty or malformed
   `ERelation.txt` fails the activation for every operator, and it is retried up to
   `max_failure` attempts. A Filter whose `ERelation.txt` has only the header still means
   "filtered out", and a SplitMap may still produce no tuples.
2. **Exit codes** *(implemented)*. As in the original, a non-zero exit code alone is not a
   failure: an activation fails when its output cannot be extracted. The new opt-in setting
   `fail_on_nonzero_exit="true"` on `<executionWorkflow>` also fails it on a non-zero exit code.
3. **No command rewriting** *(implemented)*. The original appended `> EResult.txt 2> EErr.txt`
   to the command and then replaced every `>` with `>>`, which broke users' own redirects
   (and redirected only the last command of `a; b`). Now the whole command's standard output
   and error go to `EResult.txt` and `EErr.txt`, and the command runs unchanged in
   `bash -c`, in its own process group so that a timeout or a lost worker can stop all of it.
4. **Deterministic numbering** *(implemented: `scicumulus.engine.planning`)*.
   Activations are created in `ik` order (REDUCE: in operand order, then `ik`) and claimed
   in `taskid` order; the original loaded them without `ORDER BY`. Workspaces are
   `<expdir>/<activity>/<n>/` from 0, as before, so a new execution of the same workflow
   reuses them. `ok` follows the order in which activations finish, as before.
5. **Defaults for missing attributes** *(implemented: `scicumulus.spec`)*. A missing
   `max_failure` means 1 attempt; a missing `reliability` turns the reliability check off;
   a missing `cores` means one slot per CPU, as before. The original crashed
   (`Integer.parseInt("")`) on the files of examples 1 and 5.
6. **Legacy XML repairs** *(implemented: `scicumulus.spec`)*. Files in the original format
   are read unchanged. Each repair is reported (`scicumulus convert --check` lists them) and
   is an error with `--strict`:

   | Code | Fault | Repair |
   |---|---|---|
   | `stray-quote` | `workflow_dir="…""` (examples 1–5): not well-formed XML | the extra quote is removed |
   | `placeholder-workflow-dir` | `\|#workflow directory#\|` | the folder of the XML file |
   | `missing-workflow-dir` | an absolute `workflow_dir` that does not exist on this machine (workflow_1) | the folder of the XML file |
   | `placeholder-template` | `template="\|#templateDir#\|"` (example 1) | no template |
   | `placeholder-database` | `<database>` with placeholders | ignored; the database comes from the command line |
   | `unnamed-dependent-input` | `<relation reltype="Input" dependency="act1"/>` with no name (examples 1–5; the original Setup failed with a `NullPointerException`) | named after the activity's output (`OMod1Act2` → `IMod1Act2`, the convention of workflow_1) and given the fields of the upstream output relation, whose data it receives |
   | `dependent-input-fields` | a named dependent input relation that declares no fields | the fields of the upstream output relation |
   | `dataset-name-case` | `filename="input.dataset"` for `Input.dataset` (examples 1 and 5; works only on case-insensitive disks) | the name on disk |

   Also new: a relative `workflow_dir` is resolved against the folder of the XML file, and
   `scicumulus convert` writes a repaired file in the same format (comments and the
   `<credentials>`, `<binary>` and `<query>` elements are dropped, and a machine password is
   not kept). DTDs and entities are refused (XXE).
7. **File names keep their case** *(implemented)*. Reduce writes `<RelationName>.hfrag`
   with the relation's name as written (the original lower-cased it, which works only on
   case-insensitive disks: `Reduce.jar` opens `IMod1Act1.hfrag`).
8. **MR_QUERY and SR_QUERY** *(implemented: `scicumulus.engine.query`)*. Unqualified table
   names refer to the workflow's own relations (example 4 writes `FROM iex4act1`; the
   original resolved it in `public` and failed). The query runs read-only, sent to PostgreSQL
   as one prepared statement so that it cannot end its read-only transaction
   (`COMMIT; DELETE …`): the original
   instead refused any SQL containing `INSERT`, `DROP` or `ALTER`, even in a field name.
   Result columns are matched to the output fields by name, aliases included; the original
   parsed the select list as text. The SQL runs on the database that holds the provenance,
   so a query must be valid there: PostgreSQL in a cluster, as in the original, and SQLite in
   local mode, where PostgreSQL-only syntax (`::` casts, for example) fails. Errors name the
   cause in the database's words (`no such table: x` on SQLite, `relation "x" does not
   exist` on PostgreSQL).
9. **Values and files** *(implemented)*.
    - A float field without `decimalplaces` is written in full (`0.5`), and an integral value
      without decimals (`34`, as before). The original rounded such fields to integers. With
      `decimalplaces` the rounding is half-even, as in the original.
    - Datasets are matched to fields by their header names, in any order and case; the
      original's `COPY … HEADER` skipped the header and matched columns by position.
    - Header names in `ERelation.txt` match fields in any case (the original required upper
      case). A field missing from `ERelation.txt` is taken from the input tuple for every
      operator; the original's Filter and Reduce looked it up in lower case and never found it.
    - Template folders are copied with their subfolders, and only text files that contain a
      `%=` tag are rewritten, so binary files in a template are left intact.
10. **Executions and failures** *(implemented: `scicumulus.engine.coordinator`, `scicumulus run`)*.
    - As in the original, `max_failure` is the number of attempts (1 when missing): a failed
      activation goes back to READY until it has failed that many times, then it is
      FINISHED_WITH_ERROR, and its activity still finishes, with the tuples that were
      produced. `failure_tries` keeps the number of failed attempts of an activation that
      finished in the end (the original reset it to 0), and every attempt has a row in
      `eactivation_attempt`.
    - With `user_interaction="true"` a failed activation stops the execution when its activity
      has nothing left to run, as in the original (which exited the JVM). The activity stays
      RUNNING and the activities after it BLOCKED.
    - Running the same workflow with the same execution tag resumes it, as in the original:
      RUNNING activations run again (their attempt is recorded as `interrupted`, not as a
      failure). New: failed activations of an activity that has not finished also get
      `max_failure` new attempts, so a run stopped by `user_interaction` can go on once the
      cause is fixed (the original stopped again at the same place).
    - Loading an activity's input and generating its activations happen in one transaction,
      and so do storing an activation's output tuples and its new status, so a crash at any
      point leaves a store that can be resumed. The original wrote these in separate steps.
    - `scicumulus run --exec-tag TAG` starts or resumes another execution; `--restart`
      deletes the execution with that tag first. The exit status is 0 when every activation
      finished, 3 when some failed `max_failure` times, 1 when the execution stopped and 130
      when interrupted (Ctrl-C or SIGTERM stops the running commands; running again resumes).
    - STA_FAF hands each free slot `activations / slots` activations at once (the slots of
      the live workers in cluster mode, the cores in local mode), as the original handed
      `activations / (ranks × cores)` to each MPI rank; DYN_FAF hands out one at a time.
    - DYN_FTF and STA_FTF pipeline MAP into MAP: see item 13.
    - A dataset must have exactly the columns of its relation's fields, in any order: the
      original's `COPY` also refused extra columns, but matched them by position.
11. **Cluster mode** *(implemented: `scicumulus.rpc`)*. The original started a fixed set of
    MPJ ranks from `machines.conf`, and the ranks exchanged MPI messages. Now:
    - Workers join and leave at any time. Each one registers, then pulls work: one `Claim`
      lists its free slots and waits (up to 5 s) for activations to run in them. A worker
      runs as many activations at once as it has slots (`--slots`, one per CPU by default).
    - Each worker holds a lease that every call to the coordinator renews; heartbeats keep it
      while activations run. A worker whose lease runs out is lost: its activations go back
      to READY without counting a failure, and their attempts are recorded as `lost`. An
      activation lost 3 times (its command may be what kills the workers) is
      FINISHED_WITH_ERROR. A worker that stops (Ctrl-C, SIGTERM) tells the coordinator, and
      its attempts are recorded as `interrupted`.
    - A result for an attempt that was handed to another worker is not taken, and a heartbeat
      tells a worker to stop activations that are no longer its own.
    - A worker's heartbeats list the activations it holds, from the moment it gets one until
      the coordinator has its result. An activation that a live worker has not listed a lease
      after it was handed out goes back to READY, recorded as `lost`: the reply to the
      worker's `Claim` never reached it (the call timed out, the connection broke). Without
      this, the execution waited forever for it. The case was found while measuring speed,
      when the machine slept with claims in flight; a test reproduces it.
    - Only the coordinator touches the provenance store; workers send the tuples and file
      descriptions they extracted. Workers see the workflow's files on shared storage, as in
      the original.
    - Each worker's machine is in `emachine` (its host name and the address the coordinator
      sees), and `eactivation_attempt.worker` names the worker that ran each attempt.
    - An optional shared token (`--token`, `SCICUMULUS_TOKEN`) is checked on every call. There
      is no TLS yet.
    - A worker ends with its execution, or with `--persistent` waits for the next
      coordinator at the same address, as the original's MPJ daemons stayed up between runs.
      A coordinator whose execution is over answers a new worker's `Register` with `over`
      instead of adding it, so a persistent worker does not join the run that just ended.
    - `docker-compose.yml` runs PostgreSQL, a coordinator and persistent workers, each in its
      own container, on a shared folder; `docker compose up --exit-code-from coordinator`
      ends with the execution. This is new: the original had no Docker files, and its
      machines were listed by hand in `machines.conf`.
12. **Redundancy, reliability and killed processes** *(implemented: `scicumulus.engine.coordinator`,
    `scicumulus.rpc.server`, `scicumulus.runner.guard`)*.
    - `redundancy="true"` works as in the original: every 15 s, an activation that has been
      RUNNING longer than mean + 2.33 × stddev of the run times of its activity's finished
      activations counts one failure and is handed out again, while the first attempt goes on.
      The first attempt to finish wins; the others are stopped and recorded as `duplicate`.
      With one finished activation the limit is its run time (the original's `stddev` was NULL,
      read as 0). Unlike the original, which marked it FINISHED_WITH_ERROR while it still ran
      (so its activity could finish without its output), an activation with no attempts left
      gets no copy and goes on running. A failed attempt does not requeue an activation while
      another attempt of it still runs.
    - `reliability` works as in the original in cluster mode: a machine's reliability is
      (attempts that finished − attempts that failed) / attempts that finished, in this
      execution, checked every 30 s; a machine below the workflow's `reliability` gets no more
      activations (those it is running finish), and its workers exit with an error. The
      original counted per JVM, and each of its threads stopped taking work at its own next
      check; here it is per machine (host name and address), so a restarted worker on that
      machine is refused too. When no
      live worker is left on a usable machine the execution stops (resumable) instead of
      waiting forever, as the original did. A missing `reliability` attribute turns the check
      off. Local mode does not apply it: there is no other machine to hand the work to.
    - When a worker or `scicumulus run` is killed outright (SIGKILL, a crash), the commands it
      started are killed too: a guard process, one per worker or run, holds a pipe to it and
      kills the commands' process groups when the pipe closes. Without it they went on
      running and writing into workspaces that a retry was using. (In the original, the
      commands of a dead JVM also went on running.)
13. **Pipelining (DYN_FTF, STA_FTF)** *(implemented: `scicumulus.engine.coordinator`)*. As in
    the original (`EWorkflow.checkPipeline`), only a MAP whose input comes from a MAP is
    pipelined, and only the first such MAP in the file for each upstream MAP; chains go on
    (MAP → MAP → MAP). Other activities wait for their dependencies to finish, as in FAF.
    A pipelined activity is PIPELINED (the original's status) from the moment its upstream
    activity starts until both have finished. What changes:
    - The original created an activation's pipelined successors when it handed the
      activation out, and sent the chain to the same MPI rank, which ran it in order; a
      successor whose predecessor had failed then failed too ("No output inserted in previous
      activity"). Now a successor is created when its predecessor's output is stored, in the
      same transaction, so a failed tuple stops there and a retried one goes on once it
      succeeds. Workers claim the later activities first, so a tuple goes through the
      pipeline before new ones start, but on any free slot, not always the same one. Files
      move between activities through the shared experiment directory, as in FAF.
    - The input relation of a pipelined activity and its numbering are the same as under
      FAF (its `ik` is the upstream `ok`; workspaces are numbered in the order tuples
      arrive), so the provenance of an execution has the same shape under either model.
    - STA_FTF hands each slot a share of the first activity of the pipeline, as STA_FAF
      does; a pipelined activity's share is computed from that activity's count, since its
      own grows as tuples arrive.
    - An execution resumed with another model goes on: a pipelined activity stays pipelined
      under FAF, and under FTF a MAP whose upstream MAP is still running gets the outputs
      stored so far, then the rest as they come.
    - On workflow_1 with 8 slots, the first final result is ready after 0.7 s instead of
      4.2 s under DYN_FAF; the whole run takes 7.6 s either way, since the slots are kept
      busy in both.
14. **Cloud mode** *(implemented: `scicumulus.cloud`, `scicumulus cloud`)*. The original's
    `SciCumulusStarter` worked only on AWS: it created a security group open to
    `0.0.0.0/0`, a key pair and instances tagged by role (CONTROL, SUPERNODE, NODE), shared
    the experiment through s3fs, started the MPJ ranks on them, and sized the cluster with
    GraspCC. What changes:
    - Machines come from a provider behind one interface (`CloudProvider`: start, list,
      stop the machines of a named cluster). Three are built in: `static` (machines you
      have, over SSH), `docker` (containers) and `aws` (EC2, through boto3). Others plug in
      through the entry point group `scicumulus.providers`.
    - Every machine runs a persistent worker, which connects out to the coordinator; the
      coordinator runs where `scicumulus cloud run` (or `scicumulus coordinator`) runs, not
      on a CONTROL instance, and there is no SUPERNODE. The security group that aws makes
      for a cluster therefore has no inbound rule; it is tagged with the cluster and
      deleted with it. No key pair is made (`-o key_name` names one of yours).
    - Credentials come from the standard AWS chain (environment, profile, instance role),
      never from the workflow file: its `<credentials>` element is ignored.
    - Shared storage is the user's: the docker provider mounts the folders, and for SSH
      machines or EC2 they must already be mounted at the same paths (NFS or EFS, for
      example). s3fs is not used.
    - How many machines, of which type, comes from a sizer (`VmSizer`). The built-in one
      takes the count and type from the options or the file's first `<vm>`, and keeps to
      `max_vm_amount`. GraspCC is not ported (see Future work).
    - The aws provider is tested only against moto, which simulates EC2; it has never run
      on a real AWS account. The docker provider is tested end to end with real containers;
      `static`, with SSH replaced by a local shell.
15. **Not ported:** constrained activations, `SLICED_MAP`, `EVALUATE` (dead code in the
    original) and Windows command handling. `SLICED_MAP` and `EVALUATE` are rejected with a
    clear error when a file is read. Nor is the CPU benchmark that the original ran on each
    machine (`EMachine` with `ALinpack`): `emachine.mflopspersecond` stays empty.

## The web interface

New in this version; the original had none. `scicumulus ui` serves pages over the same
provenance stores (see the README).

- It reads provenance through the same read-only path as `scicumulus query`, and never writes
  it: runs and Stop use the `scicumulus` commands.
- Its editor saves `SciCumulus.xml` with the same writer as `scicumulus convert`, so a saved
  file loses comments and the `<credentials>`, `<binary>` and `<query>` elements, and its
  `workflow_dir` becomes relative to the file. The previous file is kept as
  `SciCumulus.xml.bak`.
- Workflows whose activities do not have exactly one input and one output relation are shown
  but not editable.

## Schema changes

The catalog keeps the original tables, columns, status values and `'T'`/`'F'` flags
(`cworkflow`, `cactivity`, `crelation`, `cfield`, `coperand`, `eworkflow`, `eactivity`,
`eactivation`, `emachine`, `efile`, `ekeyspace`), and each workflow still has its own schema
with one table per relation (`"workflow-1".omod1act1`: `ewkfid`, `ik`, `ok`, then the fields,
with the same `_pkey`, `_fk` and `_key_index` names). A test compares the catalog's columns
with `legacy/database/frigga-chiron.sql`. Queries written for the original keep working.

What changed, and why:

| Change | Why |
|---|---|
| The catalog is created and upgraded by Alembic migrations (`public.alembic_version`) instead of a hand-run dump. | One command sets up a database, and later versions can upgrade it. |
| The PL/pgSQL `f_*` functions are gone; SciCumulus assigns ids itself from `public.scicumulus_sequence` (one row per sequence, same names). | The same code runs on SQLite and PostgreSQL. Only the coordinator writes, so ids stay unique. |
| Each table draws from its own sequence: `cworkflow` from `cwkfid_seq`, `eworkflow` from `wkfid_seq`, `cactivity` from `cactid_seq`, `eactivity` from `actid_seq`. | The original's functions shared `wkfid_seq` between `cworkflow` and `eworkflow`, and `actid_seq` between `cactivity` and `eactivity`, so ids skipped values. |
| Relation tables have no `DEFAULT nextval(...)`; `ik` and `ok` come from `<tag>.<relation>_seq` in the same table, starting at 1. | The original created these sequences at 0 and Setup consumed the 0, so the first key was 1 there too. |
| Single-column primary keys (`actid`, `relid`, `opid`, `taskid`, `fileid`) instead of `(wkfid, actid)` and similar. | The original also had unique indexes on those columns, so nothing that was unique stops being unique. `ekeyspace` refers to `eactivation` by `taskid`. |
| `text` instead of `varchar(n)` for names, paths, command lines and the `string`/`file` fields of relations. | `eactivation.workspace varchar(150)`, `cfield.fname varchar(20)` and `varchar(250)` file paths failed on long paths and names. |
| `eworkflow` has a unique `(tag, tagexec)`. | An execution tag identifies the run that `scicumulus run` resumes. |
| **New table** `eactivation_attempt(taskid, attempt, machineid, worker, slot, starttime, endtime, exitstatus, outcome, error)`; `outcome` is `running`, `succeeded`, `failed`, `interrupted` (the worker or run stopped), `lost` (the worker stopped answering) or `duplicate` (another attempt of the activation finished first). | One row per attempt. `eactivation` keeps only the last one, which hides retries and copies. |
| `ekeyspace`: the `OUTPUT` row of an activation is written when it finishes with tuples (`iik`..`fik` are their `ok` values); the original wrote it with empty keys at generation and filled it in later. For REDUCE, the `INPUT` row's `iik` and `fik` are the smallest and largest `ik` of the group, whose tuples are those with the operand values of `iik`. | One write per activation, in the transaction that stores its tuples. A REDUCE group is not a contiguous key range, which the original's key ranges assumed. |
| No `CLUSTER ON`. | PostgreSQL maintenance with no effect on results. |

**SQLite layout (local mode).** A store folder, by default `.scicumulus/` in the
experiment directory, holds `main.db` (empty), `public.db` (the catalog, attached as `public`)
and one `<tag>.db` per workflow (attached as `"<tag>"`). A commit is atomic across these files.
SQLite attaches at most 10 databases, so a folder holds at most 9 workflows; use another
folder or PostgreSQL for more.

## Future work

- SCQP (only a binary jar exists), the SciPhy workflow, and porting GraspCC: a pluggable
  `VmSizer` interface is provided instead (entry point group `scicumulus.sizers`); its
  `SizingRequest` carries the provenance store, so a sizer can use past executions as
  GraspCC did.

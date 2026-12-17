# Migrating SciCumulus from Java/MPJ to Python

This document records how the original SciCumulus (Java 7, MPJ Express, PostgreSQL)
is being reimplemented in Python, what was kept, what changed and why. It is updated
at every step of the migration; sections marked *planned* are not implemented yet.

## Where the original code is

The original code is commit `f507250` of this repository. Commit `8381f83`
("Refactoring") replaced it with an unrelated ~130-line placeholder, which this
branch removes. Read the original with `git show f507250:<path>` or
`git archive f507250`; nothing in this branch depends on it at run time.

## What was restored from f507250, and how

| Original | Here | Notes |
|---|---|---|
| `Examples/example_1.zip` … `example_5.zip` | `examples/example_1` … `example_5` | Unpacked. `SciCumulus.xml`, the jars and the datasets are byte-for-byte the originals. |
| `Examples/example_4.zip`: `exp/Input (Cópia em conflito … 2015-03-11).dataset` | `examples/example_4/exp/Input-with-F.dataset` | Renamed to an ASCII name. It is the only dataset with the `F` column that example 4's query (`WHERE F>0`) needs; the plain `Input.dataset` lacks it, so example 4 could not run as shipped. |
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
| `SciCumulusCore` (`chiron`): `Chiron`, `EBody`, `EHead`, `EListener` | `scicumulus.engine` (scheduler, operators), `scicumulus.runner` (instrument, execute, extract), `scicumulus.rpc` (coordinator and workers over gRPC) |
| `VSDatabase` `M_DB` / `M_Query`, PL/pgSQL `f_*` | `scicumulus.provenance` (SQLAlchemy Core, SQLite or PostgreSQL) |
| MPJ ranks, `machines.conf` | a coordinator and pull-based workers with leases and heartbeats |
| `SciCumulusStarter` (AWS, s3fs, GraspCC) | `scicumulus.cloud` (`CloudProvider`, `VmSizer` interfaces) |

## Behaviour that changes on purpose

Each change keeps the original meaning where the original worked. A change is *planned*
until the step that implements it, which adds a test for it.

1. **Every operator fails like Map** *(runner implemented: `scicumulus.runner`; retries come
   with the scheduler)*. The original's Filter, Reduce and SplitMap caught their extraction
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
4. **Deterministic numbering** *(generation implemented: `scicumulus.engine.planning`)*.
   Activations are created in `ik` order (REDUCE: in operand order, then `ik`); the
   original loaded them without `ORDER BY`. Workspaces are `<expdir>/<activity>/<n>/`
   from 0, as before.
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
   original resolved it in `public` and failed). The query runs read-only: the original
   instead refused any SQL containing `INSERT`, `DROP` or `ALTER`, even in a field name.
   Result columns are matched to the output fields by name, aliases included; the original
   parsed the select list as text.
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
10. **Not ported:** constrained activations, `SLICED_MAP`, `EVALUATE` (dead code in the
    original) and Windows command handling. `SLICED_MAP` and `EVALUATE` are rejected with a
    clear error when a file is read.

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
| **New table** `eactivation_attempt(taskid, attempt, machineid, worker, slot, starttime, endtime, exitstatus, outcome, error)`. | One row per attempt. `eactivation` keeps only the last one, which hides retries. |
| No `CLUSTER ON`. | PostgreSQL maintenance with no effect on results. |

**SQLite layout (local mode).** A store folder, by default `.scicumulus/` in the
experiment directory, holds `main.db` (empty), `public.db` (the catalog, attached as `public`)
and one `<tag>.db` per workflow (attached as `"<tag>"`). A commit is atomic across these files.
SQLite attaches at most 10 databases, so a folder holds at most 9 workflows; use another
folder or PostgreSQL for more.

## Future work

- SCQP (only a binary jar exists), the SciPhy workflow, and porting GraspCC: a pluggable
  `VmSizer` interface is provided instead.

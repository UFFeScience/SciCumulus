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

## Mapping of the original modules (*planned*, filled in step by step)

| Original | Python |
|---|---|
| `SciCumulusSetup` (`chiron.setup`): XML → catalog, relation tables | `scicumulus.spec`, `scicumulus.provenance` (`scicumulus setup`) |
| `SciCumulusCore` (`chiron`): `Chiron`, `EBody`, `EHead`, `EListener` | `scicumulus.engine` (scheduler, operators), `scicumulus.runner` (instrument, execute, extract), `scicumulus.rpc` (coordinator and workers over gRPC) |
| `VSDatabase` `M_DB` / `M_Query`, PL/pgSQL `f_*` | `scicumulus.provenance` (SQLAlchemy Core, SQLite or PostgreSQL) |
| MPJ ranks, `machines.conf` | a coordinator and pull-based workers with leases and heartbeats |
| `SciCumulusStarter` (AWS, s3fs, GraspCC) | `scicumulus.cloud` (`CloudProvider`, `VmSizer` interfaces) |

## Behaviour that changes on purpose

Each change keeps the original meaning where the original worked. All of them are
*planned* until the step that implements them, which adds a test for each.

1. **Every operator retries.** The original retried only Map; Filter, Reduce and SplitMap
   swallowed extraction errors. Now every failed activation goes back to Ready until
   `max_failure` attempts.
2. **Exit codes.** As in the original, a non-zero exit code alone is not a failure: an
   activation fails when its output cannot be extracted. The new opt-in setting
   `fail_on_nonzero_exit` also fails it on a non-zero exit code.
3. **No command rewriting.** The original replaced every `>` in a command with `>>`, which
   broke users' own redirects. Output still goes to `EResult.txt` and `EErr.txt`.
4. **Deterministic numbering.** Activations are created and claimed in `ik` order; the
   original loaded them without `ORDER BY`.
5. **Defaults for missing attributes.** A missing `max_failure` means 1 attempt; a missing
   `reliability` turns the reliability check off. The original crashed
   (`Integer.parseInt("")`), as in examples 1 and 5.
6. **Legacy XML repairs.** Files in the original format are read unchanged; known faults are
   repaired and reported: the stray quote after `workflow_dir`, the `|#…#|` placeholders,
   an unnamed dependent input relation (an NPE in the original), and file names that differ
   only in letter case (`input.dataset` vs `Input.dataset`).
7. **File names keep their case.** Reduce writes `<RelationName>.hfrag` with the relation's
   name as written (the original lower-cased it, which works only on case-insensitive disks),
   and MR_QUERY resolves unqualified table names in the workflow's schema.
8. **Not ported:** constrained activations, `SLICED_MAP`, `EVALUATE` (dead code in the
   original) and Windows command handling.

## Schema changes (*planned*)

The catalog keeps the original tables, columns and status values (`eworkflow`, `eactivity`,
`eactivation`, `emachine`, `efile`, `ekeyspace`, `c*`), so existing queries keep working.
Additions are listed here as they land.

## Future work

- SCQP (only a binary jar exists), the SciPhy workflow, and porting GraspCC: a pluggable
  `VmSizer` interface is provided instead.

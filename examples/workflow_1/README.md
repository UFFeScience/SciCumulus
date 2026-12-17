# workflow_1: Map → Map with a template

Two MAP activities over 40 tuples. `act1` runs a script copied from a template folder;
`act2` runs a program directly. The program sleeps, so this workflow takes a while, and it
fails on purpose for one input value, which makes it the example for `max_failure`.

```
Input.dataset ──► act1 (MAP, template) ──► OMod1Act1 ──► act2 (MAP) ──► OMod1Act2
  40 tuples        ./experiment.cmd          ID;T2         Sleep.jar      ID;T2
```

- `Input.dataset` has 40 tuples `ID;T1;T2`: IDs 1 to 10, four times each, with `T2`
  between 300 and 1200.
- `act1` has `template="%=WFDIR%/template"` and `activation="./experiment.cmd"`. For each
  activation SciCumulus copies `template/` into the workspace `exp/act1/<n>/`, replaces the
  tags in its text files, and runs `./experiment.cmd`, which then reads
  `java -jar …/bin/Sleep.jar ID=1 T2=300`.
- `act2` runs `java -jar %=WFDIR%/bin/Sleep.jar ID=%=ID% T2=%=T2%` once per tuple of
  `act1`'s output.
- This `Sleep.jar` sleeps for each argument's value in milliseconds (`T2=300` sleeps
  0.3 s) and writes its arguments to `ERelation.txt`. When `T1` or `T2` is `123` it prints
  `Error!!!!`, writes nothing and exits with status 124.
- The file sets `cores="1"`, `max_failure="5"` and `execmodel="DYN_FAF"`.

## Run it

Needs Java on your `PATH` (see [the examples' README](../README.md)). From the repository root:

```bash
uv run scicumulus run examples/workflow_1/SciCumulus.xml
```

It takes about 50 seconds on one core, as the file asks. To run eight activations at a
time instead (about 7 seconds):

```bash
uv run scicumulus run examples/workflow_1/SciCumulus.xml --cores 8
```

## Expected output

Standard output (times vary):

```
workflow-1: execution workflow_1-1 (id 1) finished in 50.2 s
activity  operator  status    activations  finished  failed  output
act1      MAP       FINISHED  40           40        0       40 tuple(s) in OMod1Act1
act2      MAP       FINISHED  40           40        0       40 tuple(s) in OMod1Act2
provenance: …/examples/workflow_1/exp/.scicumulus
```

Standard error first notes that the `<binary>` element is ignored and that the
`workflow_dir` in the file (a folder on the original author's machine) does not exist, so
the folder of `SciCumulus.xml` is used. The workflow's tag is `workflow-1`, so its
relations are in the schema `workflow-1`.

The final relation, grouped by `ID`:

```bash
uv run scicumulus query examples/workflow_1/SciCumulus.xml "SELECT id, count(*), sum(t2) FROM omod1act2 GROUP BY id ORDER BY id"
```

```
id;count(*);sum(t2)
1;4;1200
2;4;1200
3;4;2000
4;4;1600
5;4;2000
6;4;1600
7;4;2800
8;4;3200
9;4;4800
10;4;1600
```

## Seeing retries

Change one `T2` in `exp/Input.dataset` to `123` and run with `--restart`. That activation
of `act1` fails five times (`max_failure="5"`), is marked `FINISHED_WITH_ERROR`, and the
workflow goes on with the other 39 tuples; the command exits with status 3. Each attempt is
in the provenance:

```bash
uv run scicumulus query examples/workflow_1/SciCumulus.xml "SELECT taskid, attempt, outcome, error FROM public.eactivation_attempt WHERE outcome = 'failed'"
```

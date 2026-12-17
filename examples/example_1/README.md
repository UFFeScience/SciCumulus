# Example 1: Map → Map

Two MAP activities in a row. `act1` runs `Sleep.jar` once per tuple of `Input.dataset`;
`act2` runs it again once per tuple that `act1` produced.

```
Input.dataset ──► act1 (MAP) ──► OMod1Act1 ──► act2 (MAP) ──► OMod1Act2
  ID;T1;T2        Sleep.jar       ID;T2         Sleep.jar       ID;T2
```

- `Input.dataset` has three tuples: `ID;T1;T2` = `0;12;34`, `1;45;23`, `2;56;90`.
- `act1` (`java -jar %=WFDIR%/bin/Sleep.jar ID=%=ID% T2=%=T2%`) gets one activation per
  tuple. SciCumulus replaces `%=ID%` and `%=T2%` with the tuple's values, runs the command
  in the activation's workspace `exp/act1/<n>/`, and reads the program's `ERelation.txt`.
  `Sleep.jar` writes its arguments back (`ID;T2` then `0;34`), so `OMod1Act1` holds `ID`
  and `T2` of each tuple; `T1` is an input field only.
- `act2` depends on `act1`: its input relation is `act1`'s output. The original file does
  not name that relation, so SciCumulus names it `IMod1Act2` and says so.

## Run it

Needs Java on your `PATH` (see [the examples' README](../README.md)). From the repository root:

```bash
uv run scicumulus run examples/example_1/SciCumulus.xml
```

## Expected output

Standard output (times vary):

```
example_1: execution example_1 (id 1) finished in 0.1 s
activity  operator  status    activations  finished  failed  output
act1      MAP       FINISHED  3            3         0       3 tuple(s) in OMod1Act1
act2      MAP       FINISHED  3            3         0       3 tuple(s) in OMod1Act2
provenance: …/examples/example_1/exp/.scicumulus
```

Standard error first lists the repairs of the original file (a stray quote, the placeholder
template and workflow directory, the unnamed relation, `input.dataset` written in lower
case, no `max_failure`), then:

```
execution example_1 (id 1) in …/examples/example_1/exp/.scicumulus
act1 (MAP): 3 input tuple(s), 3 activation(s)
act1 finished: 3 finished, 0 failed
act2 (MAP): 3 input tuple(s), 3 activation(s)
act2 finished: 3 finished, 0 failed
```

The final relation:

```bash
uv run scicumulus query examples/example_1/SciCumulus.xml "SELECT id, t2 FROM omod1act2 ORDER BY id"
```

```
id;t2
0;34
1;23
2;90
```

The activations, with the command each one ran:

```bash
uv run scicumulus query examples/example_1/SciCumulus.xml "SELECT taskid, status, workspace, commandline FROM public.eactivation ORDER BY taskid"
```

Six rows, all `FINISHED`: tasks 1 to 3 in `exp/act1/0` to `exp/act1/2`, tasks 4 to 6 in
`exp/act2/0` to `exp/act2/2`, each running `java -jar …/bin/Sleep.jar ID=<id> T2=<t2>`.

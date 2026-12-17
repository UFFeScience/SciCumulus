# Example 2: SplitMap → Map

A SPLIT_MAP activity turns one tuple into ten; a MAP activity then runs once per tuple.

```
Input.dataset ──► act1 (SPLIT_MAP) ──► OEx2Act1 ──► act2 (MAP) ──► OEx2Act2
  1 tuple          SplitMap.jar         10 tuples      Sleep.jar      10 tuples
```

- `Input.dataset` has one tuple: `ID;T1;T2` = `0;12;34`.
- `act1` runs `java -jar %=WFDIR%/bin/SplitMap.jar T2=%=T2%` once. `SplitMap.jar` writes
  ten lines to `ERelation.txt`, `ID` 0 to 9, each with the input's `T2`. With SPLIT_MAP
  every line becomes an output tuple, and all ten keep the input tuple's key (`ik`).
- `act2` runs `Sleep.jar` once per tuple of `act1`'s output: ten activations.

## Run it

Needs Java on your `PATH` (see [the examples' README](../README.md)). From the repository root:

```bash
uv run scicumulus run examples/example_2/SciCumulus.xml
```

## Expected output

Standard output (times vary):

```
example_2: execution example_2 (id 1) finished in 0.2 s
activity  operator   status    activations  finished  failed  output
act1      SPLIT_MAP  FINISHED  1            1         0       10 tuple(s) in OEx2Act1
act2      MAP        FINISHED  10           10        0       10 tuple(s) in OEx2Act2
provenance: …/examples/example_2/exp/.scicumulus
```

Standard error lists the repairs of the original file (a stray quote, the placeholder
workflow directory and database, the unnamed relation), then the progress of each activity.

The output of the SPLIT_MAP, with its keys:

```bash
uv run scicumulus query examples/example_2/SciCumulus.xml "SELECT ik, ok, id, t2 FROM oex2act1 ORDER BY ok"
```

```
ik;ok;id;t2
1;1;0;34
1;2;1;34
1;3;2;34
1;4;3;34
1;5;4;34
1;6;5;34
1;7;6;34
1;8;7;34
1;9;8;34
1;10;9;34
```

`OEx2Act2` holds the same ten `(id, t2)` pairs.

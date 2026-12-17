# Example 5: Reduce → Map

A REDUCE activity runs once per group of tuples with the same value of its operand; a MAP
activity runs on the reduced tuples.

```
Input.dataset ──► act1 (REDUCE by T1) ──► OMod1Act1 ──► act2 (MAP) ──► OMod1Act2
  6 tuples         Reduce.jar              3 tuples       Sleep.jar      3 tuples
```

- `Input.dataset` has six tuples `ID;T1;T2`, two for each `T1` of 2000, 3000 and 6000.
- `act1` is `type="REDUCE" operand="T1"`: one activation per value of `T1`, three in all.
  Before running it, SciCumulus writes the group's tuples to `IMod1Act1.hfrag` (named after
  the input relation) in the activation's workspace, a header and one line per tuple:

  ```
  ID;T1;T2
  4;2000;2300
  5;2000;9000
  ```

  `java -jar %=WFDIR%/bin/Reduce.jar IMod1Act1` reads that file and writes one tuple: the
  group's smallest `ID`, its `T1` and the sum of its `T2`. The output tuple's key (`ik`) is
  the key of the group's first tuple.
- `act2` runs `Sleep.jar` once per reduced tuple.

## Run it

Needs Java on your `PATH` (see [the examples' README](../README.md)). From the repository root:

```bash
uv run scicumulus run examples/example_5/SciCumulus.xml
```

## Expected output

Standard output (times vary):

```
example_5: execution example_5 (id 1) finished in 0.2 s
activity  operator  status    activations  finished  failed  output
act1      REDUCE    FINISHED  3            3         0       3 tuple(s) in OMod1Act1
act2      MAP       FINISHED  3            3         0       3 tuple(s) in OMod1Act2
provenance: …/examples/example_5/exp/.scicumulus
```

Standard error lists the repairs of the original file (a stray quote, the placeholder
workflow directory and database, the unnamed relation, `input.dataset` written in lower
case, no `max_failure`), then:

```
act1 (REDUCE): 6 input tuple(s), 3 activation(s)
act1 finished: 3 finished, 0 failed
act2 (MAP): 3 input tuple(s), 3 activation(s)
act2 finished: 3 finished, 0 failed
```

The final relation:

```bash
uv run scicumulus query examples/example_5/SciCumulus.xml "SELECT id, t2 FROM omod1act2 ORDER BY id"
```

```
id;t2
0;5700
2;12400
4;11300
```

Activation `exp/act1/0` is the `T1 = 2000` group (IDs 4 and 5), `exp/act1/1` is
`T1 = 3000` (IDs 2 and 3) and `exp/act1/2` is `T1 = 6000` (IDs 0 and 1): groups are numbered
in operand order. The order of the rows in `OMod1Act1` (`ok`) follows the order in which the
activations finished, which can change from run to run.

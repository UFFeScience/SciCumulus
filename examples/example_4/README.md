# Example 4: MR_QUERY → Map

An activity that is an SQL query over the workflow's relations, followed by a MAP.

```
Input.dataset ──► act1 (MR_QUERY) ──► OEx4Act1 ──► act2 (MAP) ──► OEx4Act2
  ID;T1;T2;F       WHERE F>0           ID;T2         Sleep.jar      ID;T2
```

- `Input.dataset` has three tuples `ID;T1;T2;F`, all with `F = 1`.
- `act1` creates no activations. SciCumulus runs its SQL,
  `SELECT EWKFID, %=KEY%, ID, T2 FROM iex4act1 WHERE F>0 AND ewkfid=%=EWKFID%`, with `%=KEY%`
  replaced by `IK` and `%=EWKFID%` by the execution's id, and stores the result in
  `OEx4Act1`. `iex4act1` is the workflow's own input relation. The query runs read-only.
- `act2` runs `Sleep.jar` once per tuple the query returned.

**About the dataset.** The workflow declares an `F` field and the query filters on it, but
the `Input.dataset` shipped with the original example had no `F` column, so the original
could not load it either. The original repository also had a copy of the dataset with `F`
(a file-sync conflict copy); it is now `exp/Input.dataset`, and the dataset without `F` is
kept as `exp/Input-without-F.dataset`. `SciCumulus.xml` is unchanged.

## Run it

Needs Java on your `PATH` (see [the examples' README](../README.md)). From the repository root:

```bash
uv run scicumulus run examples/example_4/SciCumulus.xml
```

## Expected output

Standard output (times vary):

```
example_4: execution example_4 (id 1) finished in 0.1 s
activity  operator  status    activations  finished  failed  output
act1      MR_QUERY  FINISHED  -            -         -       3 tuple(s) in OEx4Act1
act2      MAP       FINISHED  3            3         0       3 tuple(s) in OEx4Act2
provenance: …/examples/example_4/exp/.scicumulus
```

Standard error lists the repairs of the original file (a stray quote, the placeholder
workflow directory and database, the unnamed relation), then:

```
act1 (MR_QUERY): 3 input tuple(s)
act1 finished: the query returned 3 tuple(s)
act2 (MAP): 3 input tuple(s), 3 activation(s)
act2 finished: 3 finished, 0 failed
```

The query's result keeps the keys (`ik`) of the tuples it selected:

```bash
uv run scicumulus query examples/example_4/SciCumulus.xml "SELECT ik, id, t2 FROM oex4act1 ORDER BY ik"
```

```
ik;id;t2
1;0;34
2;1;23
3;2;90
```

`OEx4Act2` holds `(0,34) (1,23) (2,90)`. Set `F` to 0 in a line of `exp/Input.dataset` and
run with `--restart` to see the query drop it.

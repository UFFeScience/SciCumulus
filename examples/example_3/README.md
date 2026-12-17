# Example 3: Filter → Map

A FILTER activity drops the tuples its program rejects; a MAP activity runs on the rest.

```
Input.dataset ──► act1 (FILTER) ──► OEx3Act1 ──► act2 (MAP) ──► OEx3Act2
  6 tuples         Filter.jar        4 tuples      Sleep.jar      4 tuples
```

- `Input.dataset` has six tuples `ID;T1;T2` with `T1` of 1000, 2000 or 3000.
- `act1` runs `java -jar %=WFDIR%/bin/Filter.jar ID=%=ID% T1=%=T1% T2=%=T2%` once per tuple.
  `Filter.jar` keeps a tuple when `T1 <= 2500`: it writes the tuple to `ERelation.txt`, or
  only the header line to drop it. Six activations, four tuples kept (IDs 0, 1, 3, 5).
- `act2` runs `Sleep.jar` once per kept tuple.

## Run it

Needs Java on your `PATH` (see [the examples' README](../README.md)). From the repository root:

```bash
uv run scicumulus run examples/example_3/SciCumulus.xml
```

## Expected output

Standard output (times vary):

```
example_3: execution example_3 (id 1) finished in 0.2 s
activity  operator  status    activations  finished  failed  output
act1      FILTER    FINISHED  6            6         0       4 tuple(s) in OEx3Act1
act2      MAP       FINISHED  4            4         0       4 tuple(s) in OEx3Act2
provenance: …/examples/example_3/exp/.scicumulus
```

Standard error lists the repairs of the original file (a stray quote, the placeholder
workflow directory and database, the unnamed relation), then the progress of each activity.

The tuples the filter kept:

```bash
uv run scicumulus query examples/example_3/SciCumulus.xml "SELECT id, t1, t2 FROM oex3act1 ORDER BY id"
```

```
id;t1;t2
0;1000;1001
1;2000;2001
3;2000;2002
5;1000;1002
```

`OEx3Act2` holds `(0,1001) (1,2001) (3,2002) (5,1002)`.

# Examples

The examples and `workflow_1` from the original SciCumulus, with their original
`SciCumulus.xml` files, programs (`bin/*.jar`) and datasets. Each one runs on one machine
with one command, with no database server: provenance goes to an SQLite store in the
example's `exp/.scicumulus/` folder.

| Example | Operators | What it shows |
|---|---|---|
| [example_1](example_1/README.md) | MAP → MAP | one activation per tuple, a dependent relation |
| [example_2](example_2/README.md) | SPLIT_MAP → MAP | one tuple becomes ten |
| [example_3](example_3/README.md) | FILTER → MAP | tuples dropped by a program |
| [example_4](example_4/README.md) | MR_QUERY → MAP | an activity that is an SQL query |
| [example_5](example_5/README.md) | REDUCE → MAP | groups of tuples, `.hfrag` files |
| [workflow_1](workflow_1/README.md) | MAP → MAP | a template folder, `max_failure`, a program that can fail |

## What you need

- [uv](https://docs.astral.sh/uv/) (it installs Python and SciCumulus the first time you
  run `uv run`).
- Java 8 or newer on your `PATH`, because the examples' programs are jar files
  (`java -version` must work). On macOS with Homebrew: `brew install openjdk`, then
  `export PATH="$(brew --prefix openjdk)/bin:$PATH"`.

## Running one

From the repository root:

```bash
uv run scicumulus run examples/example_1/SciCumulus.xml
```

Before running, SciCumulus lists on standard error what it repaired in the original file:
placeholders such as `|#workflow directory#|`, a stray quote, relations without a name. The
file itself is not changed; `scicumulus convert` writes a clean copy. Then it reports each
activity as it starts and finishes, and prints a summary on standard output. The exit
status is 0 when every activation finished.

A run writes into the example's `exp/` folder, which git ignores:

- `exp/<activity>/<n>/`: the workspace of each activation, with `ERelation.txt` (its
  output), `EResult.txt` and `EErr.txt` (its standard output and error);
- `exp/.scicumulus/`: the provenance store.

Look at the results with SQL (read-only; relation names are lower case):

```bash
uv run scicumulus query examples/example_1/SciCumulus.xml "SELECT id, t2 FROM omod1act2"
```

```bash
uv run scicumulus query examples/example_1/SciCumulus.xml "SELECT taskid, status, workspace FROM public.eactivation"
```

Running the same command again resumes the execution named by `workflow_exectag`; once it
has finished there is nothing left to do. Run it again from the start with `--restart`, or
as a new execution with `--exec-tag another-name`. Remove everything a run wrote with
`rm -r examples/example_1/exp/.scicumulus examples/example_1/exp/act*`.

## How these were checked

`tests/integration/test_examples.py` runs each example on a copy of its folder and checks
its output relations against what the original computes for the same inputs, and the
provenance it leaves (activities, activations, attempts, key spaces and the keys between
relations). The expected outputs in the READMEs below are the outputs of those runs.

# SciCumulus

SciCumulus runs scientific workflows made of algebraic activities (Map, SplitMap,
Reduce, Filter, MRQuery), generates their activations from relations of tuples, runs
them in parallel and records their provenance in a relational database.

This branch reimplements SciCumulus in Python. **It is work in progress**: the engine is
being ported step by step, and this file will say what works as each step lands.

- The original Java code is commit `f507250`.
- What changes, and why: [docs/MIGRATION.md](docs/MIGRATION.md).
- The original examples are in [examples/](examples/), unchanged.

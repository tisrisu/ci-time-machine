# CI Time Machine

Replays a Python project's real history to measure test-selection strategies. It plants small bugs in the lines each past commit changed, records which tests catch them, and scores each strategy by how much test time it needs to catch how many bugs, without ever letting a strategy see the future.

Work in progress. The plan is in [docs/plan](docs/plan/summary.md).

## Dataset

> **Do not use versions 1.0 and 1.1 for networkx.** Most of its bugs are marked `survived` although no test was run on them, and test ids of networkx and more-itertools contain a build folder. click and marshmallow are not affected. The cause is fixed; a rebuilt version will replace them. Details: [phase-3.md](docs/plan/phase-3.md#wrong-labels-in-10-and-11).

1,200 commits of four Python projects, 7,499 planted bugs and which tests caught each one. Free to download from [Hugging Face](https://huggingface.co/datasets/tisrisu/ci-time-machine) or the [GitHub releases](https://github.com/tisrisu/ci-time-machine/releases/tag/dataset-v1.0). How to load it, the numbers and how it was built: [docs/dataset.md](docs/dataset.md).

## First result

![Planted bugs caught against time spent, for three test orderings, on 300 click commits](docs/img/first-result.svg)

300 commits of [click](https://github.com/pallets/click) (2023-08 to 2026-12), 2,126 planted bugs, 1,215 of them caught by at least one test. Running first the tests that covered the changed lines in the previous commit catches 68% of the bugs in modified lines after 5% of the test time; the usual order catches 34% and a random order 58%. On a suite this fast, though, pytest's fixed start-up (about 10 s against 5 s of tests) dwarfs the tests themselves: counting it, no ordering catches anything in the first half of the run (top row). The full engine and the other repos come in Phase 4.

Query the dataset:

```
uv run python scripts/demo_query.py data/dataset/click/v1
```

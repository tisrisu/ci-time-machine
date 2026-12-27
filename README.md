# CI Time Machine

Replays a Python project's real history to measure test-selection strategies. It plants small bugs in the lines each past commit changed, records which tests catch them, and scores each strategy by how much test time it needs to catch how many bugs, without ever letting a strategy see the future.

Work in progress. The plan is in [docs/plan](docs/plan/summary.md).

## Dataset

1,200 commits of four Python projects, 7,480 planted bugs and which tests caught each one. Free to download from [Hugging Face](https://huggingface.co/datasets/tisrisu/ci-time-machine) or the [GitHub releases](https://github.com/tisrisu/ci-time-machine/releases/tag/dataset-v2.0). How to load it, the numbers and how it was built: [docs/dataset.md](docs/dataset.md). Do not use the older versions 1.0 and 1.1: most of their networkx results are [wrong](docs/plan/phase-3.md#wrong-labels-in-10-and-11).

## Which tests should run first?

![Planted bugs caught against the share of time spent, for every ordering, with and without start-up](docs/img/eval-budget.svg)

Seven ways to order the tests, replayed over 449 commits of the four projects. Each one sees only what a CI system would have known at that commit.

- Running first the tests that ran the changed lines last time (`coverage`) finds 96.5% of the planted bugs in the first 20% of test time. The usual order finds 49.1%, a random order 70.2%.
- On two of the four projects, simply running the fastest tests first does as well.
- A learned ranker (LightGBM) is not clearly better than `coverage`: 0.47 points ahead on commits it was not tuned on, with a 95% interval from 0.78 behind to 1.76 ahead. By the rule fixed beforehand, `coverage` stays the default.
- On suites that take a second or two, ordering saves almost nothing, because pytest's start-up is most of the run (right-hand chart).

All results, with intervals, a comparison with pytest-testmon, and what could be wrong with them: [docs/eval.md](docs/eval.md).

Query the dataset:

```
uv run python scripts/demo_query.py data/dataset/click/v1
```

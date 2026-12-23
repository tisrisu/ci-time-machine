# The dataset

The dataset records which tests catch which planted bugs, commit by commit, on four Python projects. It is free to download and use. Each release is published in two places with the same files:

- Hugging Face: [tisrisu/ci-time-machine](https://huggingface.co/datasets/tisrisu/ci-time-machine). Each version has a tag, such as [`dataset-v2.0`](https://huggingface.co/datasets/tisrisu/ci-time-machine/tree/dataset-v2.0).
- GitHub releases: [`dataset-v2.0`](https://github.com/tisrisu/ci-time-machine/releases/tag/dataset-v2.0). The files are under "Assets".

The tables and their columns are described in the [dataset card](dataset-card.md), which is also the README on Hugging Face.

> **Do not use versions 1.0 and 1.1 for networkx.** Most of its bugs are marked `survived` although no test was run on them, and test ids of networkx and more-itertools contain a build folder. click and marshmallow are not affected. Version 2.0 is rebuilt from scratch with the cause fixed. Details: [phase-3.md](plan/phase-3.md#wrong-labels-in-10-and-11).

## Get it

Download a version and check it:

```
gh release download dataset-v2.0 -R tisrisu/ci-time-machine -D data/dataset/v2.0
uv run ctm validate data/dataset/v2.0
uv run python scripts/demo_query.py data/dataset/v2.0
```

`ctm validate` checks the schema, the links between tables, the row counts and the SHA-256 of every file against `manifest.json`.

DuckDB can also read a table straight from Hugging Face, without downloading the rest:

```python
import duckdb

url = "https://huggingface.co/datasets/tisrisu/ci-time-machine/resolve/dataset-v2.0/mutants.parquet"
duckdb.sql(f"SELECT repo, status, count(*) FROM '{url}' GROUP BY ALL ORDER BY ALL").show()
```

Hugging Face answers range requests from web pages on any site (`Access-Control-Allow-Origin: *`), so a browser can read parts of a table too. GitHub release downloads send no such header, so web pages must use the Hugging Face copy.

## Version 2.0

Published 2026-12-23 from build run [51239295791](https://github.com/tisrisu/ci-time-machine/actions/runs/51239295791). 300 commits per project, at most 200 planted bugs per commit.

| Project | Commits | First | Last | Tests | Bugs planted | Caught | Survived | Timeout | No report |
|---|---|---|---|---|---|---|---|---|---|
| click | 300 | 2023-08-20 | 2026-12-09 | 1,324 | 2,126 | 1,468 | 620 | 21 | 17 |
| marshmallow | 300 | 2024-04-17 | 2026-12-19 | 1,178 | 513 | 353 | 77 | 0 | 83 |
| more-itertools | 300 | 2023-11-06 | 2026-12-17 | 689 | 2,009 | 1,643 | 327 | 39 | 0 |
| networkx | 300 | 2026-01-05 | 2026-12-22 | 9,825 | 2,832 | 2,223 | 559 | 41 | 9 |
| **All** | **1,200** | | | | **7,480** | **5,687** | **1,583** | **101** | **109** |

Tests is the median number of tests per commit. All 1,200 commits installed and passed their baseline.

| Table | Rows | Size |
|---|---|---|
| `commits` | 1,200 | 0.1 MB |
| `tests` | 3,859,842 | 8.8 MB |
| `mutants` | 7,480 | 0.3 MB |
| `kills` | 287,999 | 0.4 MB |
| `coverage` | 32,495,313 | 135 MB |
| `repos` | 4 | under 0.1 MB |

`coverage` is most of the size. 88% of its rows are networkx, whose suite has about seven times as many tests as click's.

### What the outcomes mean

- **Caught:** at least one test failed with the bug in place and passed in both clean runs.
- **Survived:** every test that ran still passed.
- **Timeout:** the run took longer than `max(60 s, 3 x baseline wall time)`.
- **No report:** pytest ran no test, or died before its report was complete. Most of these bugs break the package while it is imported, for example `TypeVar("F", bound=...)` with its first argument dropped; 76 of the 109 come from dropping an argument. In networkx, one bug that repeats a loop without end made pytest die in the middle of its report. 83 of the 109 are in marshmallow, 16% of its bugs.

Timeout and no-report rows have no label. Leave them out when scoring a strategy.

### How stable the labels are

An earlier build with the same labelling stopped after 7,424 of the 7,480 bugs. For 34 of them (0.5%) the outcome differs from version 2.0. 23 of the 34 come from one unreliable click test, `test_echo_via_pager`, which fails at random; nine are changes to or from a timeout, and two are networkx bugs that went from survived to caught.

## How it was built

The `dataset-build` workflow plans the commits, splits them into 60 jobs of about equal length, builds each job on its own GitHub runner and merges the results.

| Step | Jobs | Runner minutes |
|---|---|---|
| Plan and merge | 2 | 2 |
| marshmallow | 4 | 30 |
| click | 8 | 132 |
| more-itertools | 9 | 294 |
| networkx | 39 | 1,868 |
| **All** | **62** | **2,327 (39 hours)** |

The build took 1 hour 58 minutes from start to end, because up to 40 jobs run at once. It cost nothing: the repository is public, so GitHub's runners are free.

The `dataset-release` workflow then took 89 seconds. It checks that the run is a successful build of `main`, validates the dataset, uploads it to both places, downloads both copies and validates them again. After the release, both copies were downloaded once more without logging in, and all seven files matched the build byte for byte.

## New versions

The `dataset-weekly` workflow runs every Monday at 03:17 UTC and can also be started by hand. It takes the latest release, builds up to 100 new commits per project, adds them to the old rows unchanged, and publishes the next minor version (2.1, 2.2, ...). If no project has new commits, it publishes nothing.

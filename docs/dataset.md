# The dataset

The dataset records which tests catch which planted bugs, commit by commit, on four Python projects. It is free to download and use. Each release is published in two places with the same files:

- Hugging Face: [tisrisu/ci-time-machine](https://huggingface.co/datasets/tisrisu/ci-time-machine). Each version has a tag, such as [`dataset-v1.0`](https://huggingface.co/datasets/tisrisu/ci-time-machine/tree/dataset-v1.0).
- GitHub releases: [`dataset-v1.0`](https://github.com/tisrisu/ci-time-machine/releases/tag/dataset-v1.0). The files are under "Assets".

The tables and their columns are described in the [dataset card](dataset-card.md), which is also the README on Hugging Face.

> **Do not use versions 1.0 and 1.1 for networkx.** Most of its bugs are marked `survived` although no test was run on them, and test ids of networkx and more-itertools contain a build folder. click and marshmallow are not affected. The cause is fixed; a rebuilt version will replace them. Details: [phase-3.md](plan/phase-3.md#wrong-labels-in-10-and-11).

## Get it

Download a version and check it:

```
gh release download dataset-v1.0 -R tisrisu/ci-time-machine -D data/dataset/v1.0
uv run ctm validate data/dataset/v1.0
uv run python scripts/demo_query.py data/dataset/v1.0
```

`ctm validate` checks the schema, the links between tables, the row counts and the SHA-256 of every file against `manifest.json`.

DuckDB can also read a table straight from Hugging Face, without downloading the rest:

```python
import duckdb

url = "https://huggingface.co/datasets/tisrisu/ci-time-machine/resolve/dataset-v1.0/mutants.parquet"
duckdb.sql(f"SELECT repo, status, count(*) FROM '{url}' GROUP BY ALL ORDER BY ALL").show()
```

Hugging Face answers range requests from web pages on any site (`Access-Control-Allow-Origin: *`), so a browser can read parts of a table too. GitHub release downloads send no such header, so web pages must use the Hugging Face copy.

## Version 1.0

Published 2026-12-20 from build run [50582931946](https://github.com/tisrisu/ci-time-machine/actions/runs/50582931946). 300 commits per project, at most 200 planted bugs per commit.

| Project | Commits | First | Last | Tests | Bugs planted | Caught | Survived | Timeout | No report |
|---|---|---|---|---|---|---|---|---|---|
| click | 300 | 2023-08-20 | 2026-12-09 | 1,324 | 2,126 | 1,470 | 618 | 21 | 17 |
| marshmallow | 300 | 2024-04-17 | 2026-12-19 | 1,178 | 513 | 353 | 77 | 0 | 83 |
| more-itertools | 300 | 2023-11-06 | 2026-12-17 | 689 | 2,009 | 1,645 | 326 | 38 | 0 |
| networkx | 300 | 2025-12-23 | 2026-12-17 | 9,821 | 2,851 | 692 | 2,129 | 22 | 8 |
| **All** | **1,200** | | | | **7,499** | **4,160** | **3,150** | **81** | **108** |

Tests is the median number of tests per commit. All 1,200 commits installed and passed their baseline.

| Table | Rows | Size |
|---|---|---|
| `commits` | 1,200 | 0.1 MB |
| `tests` | 3,846,189 | 21 MB |
| `mutants` | 7,499 | 0.3 MB |
| `kills` | 212,148 | 0.3 MB |
| `coverage` | 32,334,011 | 150 MB |
| `repos` | 4 | under 0.1 MB |

`coverage` is most of the size. 88% of its rows are networkx, whose suite has about seven times as many tests as click's.

### What the outcomes mean

- **Caught:** at least one test failed with the bug in place and passed in both clean runs.
- **Survived:** every test that ran still passed.
- **Timeout:** the run took longer than `max(60 s, 3 x baseline wall time)`.
- **No report:** pytest ran no test and wrote no report. In v1.0 every such bug breaks the package while it is imported, for example `TypeVar("F", bound=...)` with its first argument dropped. 76 of the 108 come from that one kind of change. Most are in marshmallow, which is why it has the most unlabelled bugs.

Timeout and no-report rows have no label. Leave them out when scoring a strategy.

## How it was built

The `dataset-build` workflow plans the commits, splits them into 60 jobs of about equal length, builds each job on its own GitHub runner and merges the results.

| Step | Jobs | Runner minutes |
|---|---|---|
| Plan and merge | 2 | 2 |
| marshmallow | 4 | 29 |
| click | 8 | 145 |
| more-itertools | 9 | 223 |
| networkx | 39 | 1,591 |
| **All** | **62** | **1,991 (33 hours)** |

The build took 1 hour 30 minutes from start to end, because up to 40 jobs run at once. It cost nothing: the repository is public, so GitHub's runners are free.

The `dataset-release` workflow then took 46 seconds. It checks that the run is a successful build of `main`, validates the dataset, uploads it to both places, downloads both copies and validates them again. After the release, both copies were downloaded once more without logging in, and all seven files matched the build byte for byte.

## New versions

The `dataset-weekly` workflow runs every Monday at 03:17 UTC and can also be started by hand. It takes the latest release, builds up to 100 new commits per project, adds them to the old rows unchanged, and publishes the next minor version (1.1, 1.2, ...). If no project has new commits, it publishes nothing.

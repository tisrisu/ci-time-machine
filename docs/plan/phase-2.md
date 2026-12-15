# Phase 2: Labelling engine and first result

Goal and "done when" list are in [phases.md](phases.md#phase-2-labelling-engine-and-first-result). This file is the task list and the record of checks.

## Decisions

- **Coverage runs inside the target environment.** `coverage` and `pytest-cov` are installed into the commit's own environment, pinned to its date like everything else, and the suite runs once with `--cov=<source dirs> --cov-context=test`. The data is exported with `coverage json --show-contexts` (available since coverage 5.0, 2019), so `ctm` reads plain JSON and needs no coverage dependency of its own, whatever coverage version the commit uses. Lines run only at import time carry the empty context; they are kept as "import" coverage, because any test can catch a mutant there.
- **Line kind.** From the `-U0` diff. A hunk that removes no lines (`-a,0`) adds only `new` lines. In any other hunk, the first `b` added lines (where `b` is the number of removed lines) are `modified` and the rest are `new`. Simple, deterministic, written down, and tested on fixtures.
- **Test identity.**
  - A test is its pytest node id, written as `classname::name` from JUnit.
  - A file renamed or moved between parent and commit (`git diff -M`) maps the old ids to the new file.
  - A test id seen in only one of the two baseline runs is an *unstable id* (for example, marshmallow's clock time in a parameter). It is excluded from catchers but not counted as flaky. "Flaky" now means the outcome changed between the runs.
- **Mutant run.**
  - For each mutant, the file is written, the suite runs, and the original bytes are written back. The file's SHA-256 is checked after every restore, and the worker's whole tree is checked again before the next commit.
  - The timeout is 3x the commit's baseline wall time, with a 30 s minimum.
  - Fast repos run the full suite. The long-suite repo runs only the tests that cover the mutated line, plus all tests if the line has import coverage.
- **Mutant cap.** All mutants up to 200 per commit; above that, a sample seeded by the commit sha. Cap and seed rule go into the manifest.
- **Cache.** The result for each mutant is stored as JSON under `.work/cache/<repo>/<sha>/<mutant id>.json`. The mutant id is the SHA-256 of the repo, sha, file, line, operator and mutated line text, plus the label version. A finished mutant is never rerun; a killed build resumes from the cache.
- **Dataset.**
  - Parquet via `pyarrow`, one shard per commit per table, merged into `data/dataset/v1/<table>.parquet` with `manifest.json`: schema version, tool version, commit range, cap, row counts, SHA-256 per file.
  - Timing columns (seconds) are kept separate so the reproducibility check can ignore them.
  - Coverage is stored as `(sha, test id, file, ranges)`, where ranges are compact strings like `3-9,12`.
- **Thin backtest and chart.**
  - Three policies:
    - `all`: suite order;
    - `random`: seeded;
    - `coverage`: the previous commit's coverage, remapped through the diff, puts the tests that cover changed lines first, then the rest.
  - One Pareto chart (time budget vs catch rate) written as an SVG with matplotlib (dev dependency group `report`) to `docs/img/first-result.svg`.
  - Phase 4 replaces all of this with the full engine.
- **New dependencies.**
  - `pyarrow` (runtime);
  - `duckdb` (dev, for the demo query and table checks);
  - `matplotlib` (group `report`).

## Tasks

| # | Task | Files | Check |
|---|---|---|---|
| 1 | Operators: return value, statement removal, argument drop; duplicate removal | `src/ctm/mutate.py` | hypothesis: every mutant parses, one line changes, line count kept |
| 2 | Line kind (new or modified) from the diff | `src/ctm/history.py` | fixture hunks |
| 3 | Test identity: renames, unstable ids, flaky by outcome only | `src/ctm/identity.py`, `src/ctm/runner.py` | fixture renames and baseline pairs |
| 4 | Coverage run and JSON parsing to per-test ranges | `src/ctm/coverage.py` | fixture JSON; ranges round-trip |
| 5 | Labelling: plant, run, record catches, restore with hash check, timeout rule, cap | `src/ctm/label.py` | fixture project; forced crash mid-mutant leaves the file restored |
| 6 | Content-addressed cache and resume | `src/ctm/label.py` | killed run resumed gives the same tables |
| 7 | Parquet schema v1, shards, merge, manifest | `src/ctm/dataset.py` | schema test; manifest hashes match files |
| 8 | `ctm build <repo> --commits N --workers W` | `src/ctm/build.py`, `src/ctm/cli.py` | golden test: fixture git repo built in the test, exact tables |
| 9 | Thin backtest (all, random, coverage with remap) and chart | `src/ctm/backtest.py`, `scripts/first_result.py` | remap fixtures; metric on hand-made tables |
| 10 | Build click: 300 commits; rebuild 50 from scratch and compare | `data/dataset/` (not committed) | identical tables except timing; timeout flip rate under 2%; coverage under 50 MB per 100 commits; no mutant left in any source file |
| 11 | README chart and DuckDB demo query | `README.md`, `docs/img/first-result.svg` | review |

Task 10 is a long run, several hours on the laptop. It starts only when the owner says so.

## Record of checks

Filled in when the phase is checked.

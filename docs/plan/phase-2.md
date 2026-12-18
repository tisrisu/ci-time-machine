# Phase 2: Labelling engine and first result

Goal and "done when" list are in [phases.md](phases.md#phase-2-labelling-engine-and-first-result). This file is the task list and the record of checks.

## Decisions

- **Coverage runs inside the target environment.** `coverage` and `pytest-cov` are installed into the commit's own environment, pinned to its date like everything else, and the suite runs once with `--cov=<source dirs> --cov-context=test`. Lines run only at import time carry the empty context; they are kept as "import" coverage, because any test can catch a mutant there.
- **Coverage is read from the `.coverage` SQLite file, not exported.** The first plan was `coverage json --show-contexts`. On click, which turns on branch coverage, the export reached 5 GB and 8.5 minutes for one commit (every arc times every test) and crashed the build at commit 135. `ctm` now opens the data file read-only with `sqlite3` and reads the `file`, `context`, `line_bits` and `arc` tables itself (schema 7, used since coverage 5.0), so it still needs no coverage dependency of its own. One commit takes 11.7 s, and the result matched coverage's own `contexts_by_lineno` for all 1,234 tests of the commit it was checked on.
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
- **Running a suite on Windows.** A venv's `python.exe` is a launcher that starts the real interpreter as a child, and some tests start processes of their own. Killing only the launcher on a timeout left the real run going and holding the output pipes, so one 30 s timeout lasted 4.3 hours. `run_tree` now kills the whole process tree (`taskkill /T`, or the process group on Linux) and writes output to temporary files instead of pipes, because a grandchild whose parent has already exited is missed by `taskkill /T` and would otherwise keep the pipe open until it ends.
- **Git checkout retries.** On Windows, `git checkout --force` in a worker tree sometimes failed with status 128, and the same checkout worked a few seconds later. `git()` now raises an error carrying git's stderr, and the worker checkout is tried up to five times, 5 s apart.
- **click pins `pytest<9.1`.** pytest 9.1 deprecates iterators as parametrize values, and click's `filterwarnings = error` turns that into a collection error for commits from 2026-06 on. click's own `uv.lock` pins pytest 9.0.2, so `repos/click.toml` caps it in `test_deps`.
- **Line remapping keeps rewritten lines.** For the `coverage` policy, an old line inside a rewritten hunk maps onto all of that hunk's new lines, and the line just before a pure insertion maps onto the inserted lines. The first version dropped these lines; since mutants sit only on changed lines, the policy then never found a covering test and fell back to suite order.
- **Backtest memory.** A commit's coverage is only used to order the next commit's tests, so `load` keeps only the rows for files that next commit changed. Reading all 2.5 million coverage rows into sets used 15.9 GB; now the chart script peaks at 4.7 GB.
- **Two clocks in the chart.** design.md counts the fixed per-run overhead in every budget. On click it is about 65% of a run (9.6 s against 5.2 s of tests on average), so every ordering catches nothing in the first half of the run. The chart shows that row, and under it the same curves on test time alone, where the orderings differ.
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
| 4 | Coverage run and reading the `.coverage` file to per-test ranges | `src/ctm/coverage.py` | fixture `.coverage` files, line and branch mode; ranges round-trip |
| 5 | Labelling: plant, run, record catches, restore with hash check, timeout rule, cap | `src/ctm/label.py` | fixture project; forced crash mid-mutant leaves the file restored |
| 6 | Content-addressed cache and resume | `src/ctm/label.py` | killed run resumed gives the same tables |
| 7 | Parquet schema v1, shards, merge, manifest | `src/ctm/dataset.py` | schema test; manifest hashes match files |
| 8 | `ctm build <repo> --commits N --workers W` | `src/ctm/build.py`, `src/ctm/cli.py` | golden test: fixture git repo built in the test, exact tables |
| 9 | Thin backtest (all, random, coverage with remap) and chart | `src/ctm/backtest.py`, `scripts/first_result.py` | remap fixtures; metric on hand-made tables |
| 10 | Build click: 300 commits; rebuild 50 from scratch and compare | `data/dataset/` (not committed) | identical tables except timing; timeout flip rate under 2%; coverage under 50 MB per 100 commits; no mutant left in any source file |
| 11 | README chart and DuckDB demo query | `README.md`, `docs/img/first-result.svg` | review |

Task 10 is a long run, several hours on the laptop. It starts only when the owner says so.

## Record of checks

Checked 2026-12-18 on the Windows laptop.

| Check | Result |
|---|---|
| `ctm build click --commits 300 --workers 3` finishes and writes a dataset with manifest | Done: 300 commits (2023-08-20 to 2026-12-09), all installed, all clean baselines; 363,262 test rows, 2,126 mutants (1,215 caught, 673 survived, 221 timeout, 17 no report) in 133 commits, 69,018 kills, 2,513,700 coverage rows |
| Rebuild from scratch, identical apart from timing and timeouts | Partly done: the rebuild stopped after 13 of the 50 commits and the owner chose to move on. On those 13, all five tables are identical apart from timing columns and mutants that timed out (`scripts/check_build.py`). `position` is left out of the comparison, because it is each commit's index within its own build |
| Timeout flip rate under 2% | Not met: 10 of 135 mutants (7.4%). Every flip timed out in the first build and finished in the rebuild. Those commits were built while hung processes from the bug fixed above (`run_tree`) were loading the laptop, with timeouts of about 40 s. Timed-out mutants carry no label, so no label is wrong. Phase 3 measures the rate again on Linux runners |
| Coverage under 50 MB per 100 commits | Done: 21.96 MB per 100 commits |
| No mutant left in any source file | Done: 0 of 300 commits |
| README shows the first chart from this dataset | Done: `docs/img/first-result.svg`, from `scripts/first_result.py click` |
| Demo: DuckDB query | Done: `scripts/demo_query.py data/dataset/click/v1` |

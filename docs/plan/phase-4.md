# Phase 4: Policies and backtest

Goal and "done when" list are in [phases.md](phases.md#phase-4-policies-and-backtest). This file is the task list and the record of checks.

## Measured before planning (2026-12-22, dataset v1.1)

| Repo | Commits with a caught bug | Caught bugs | In the 10 largest commits | Tests s | Start-up s | Start-up share of a run |
|---|---|---|---|---|---|---|
| click | 120 | 1,470 | 43% | 1.0 | 2.0 | 73% |
| marshmallow | 49 | 353 | 65% | 0.3 | 2.3 | 88% |
| more-itertools | 158 | 1,645 | 29% | 7.0 | 1.2 | 15% |
| networkx | 56 | 727 | 71% | 121 | 18.8 | 14% |

Seconds and shares are medians per commit. The networkx counts are too low, because most of its labels in v1.1 are wrong; they and the numbers built on them are measured again on v2.0 before any policy is written.

- **The planned main metric does not work on two repos.** The design counts pytest's start-up in the time budget and names "catch rate at 20% of time" as the main budget. On click and marshmallow, start-up alone uses more than 20%, so every policy would score zero.
- **A few commits hold most bugs.** Pooling all bugs would let ten networkx commits decide its result.
- **No gaps.** Every commit follows the previous one directly and has a clean baseline, so "the previous commit" is always in the dataset, apart from each repo's first.
- **History is thin on networkx.** Only 318 of its 727 caught bugs are in a file where an earlier commit had a caught bug. On the other three it is 89% or more, so `history` should do worst on networkx.
- **testmon fits.** Version 2.4.2 needs Python 3.11 and pytest below 10; every commit uses Python 3.11 to 3.14.

## Decisions

- **Two clocks, always shown together.** *Test time* leaves start-up out and compares orderings fairly. *Full time* includes it and says what a user would save. Start-up is the same for every policy, so it can hide a difference between them but never create one.
- **Main metric: catch rate at 20% of test time, and APFD-c on test time.** This changes the design, so it is fixed here, before any new policy has run. Full-time numbers stand next to it in every table, and the text says plainly that on click and marshmallow choosing tests saves little.
- **Every commit counts the same.** A commit's score is the share of its caught bugs that a policy finds; a repo's score is the mean over its commits; the overall score is the mean of the four repos. Results pooled over bugs are shown as a second view.
- **Dataset fixed at v2.0**, the rebuild that replaces the wrong networkx labels of 1.0 and 1.1 ([phase-3.md](phase-3.md#wrong-labels-in-10-and-11)). The weekly job keeps publishing versions; results must not move with it.
- **Timeout and no-report bugs are left out**, because they have no label.
- **The oracle is a reference, not a maximum.** It orders tests by the commit's own coverage, but a covering test need not catch the bug, so another policy can beat it on a commit.
- **Policies cannot see the answers.** A policy receives a `Past` object (earlier commits only) and a `Change` object (diff, source tree, test list, previous durations). The commit's own results are not in either. Only `coverage-oracle` gets the commit's coverage, through a separate route.
- **New tests go first.** Every policy except `all` and `random` puts tests that did not exist in the previous commit at the front, since a real CI would know they are new. `all` and `random` stay plain, as the status quo and the floor.
- **Coverage is read with DuckDB.** The current loader turns all 32 million coverage rows into Python objects. A query keeps only the files the next commit changed.
- **No new dependencies.** The bootstrap needs only the standard library.

## Tasks

| # | Task | Files | Check |
|---|---|---|---|
| 1 | `Past` and `Change` views, DuckDB loader | `src/ctm/replay.py` | same data as the old loader on the click dataset; memory and time for all four repos noted |
| 2 | Policies: `all`, `random`, `fastest-first`, `name-match`, `coverage`, `history`, `coverage-oracle` | `src/ctm/policies.py` | a small example with one right answer for each |
| 3 | Import graph per commit, and the `import-graph` policy | `src/ctm/imports.py` | relative, star and package imports; a cycle; a file that does not parse |
| 4 | Metrics on both clocks: catch rate at 5, 10, 20, 30, 50%, APFD-c, time to first catch, missed commits | `src/ctm/metrics.py` | values worked out by hand |
| 5 | Paired moving-block bootstrap, block length 20, 2,000 resamples, fixed seed | `src/ctm/metrics.py` | same seed, same interval; a planted difference is found, no difference is not |
| 6 | Engine, splits (repo, line kind, difficulty), `ctm backtest <folder>` | `src/ctm/backtest.py`, `src/ctm/cli.py` | reproduces the Phase 2 click numbers: 68, 58 and 34% |
| 7 | Leak guards in CI: future rows, own labels, own durations, commit order | `tests/test_leaks.py` | each guard fails when its leak is planted |
| 8 | testmon comparison, 15 commits per repo | `scripts/compare_testmon.py` | overlap per repo, with the commits it could not run |
| 9 | Charts with the oracle line, and the new-versus-modified chart | `scripts/eval_charts.py`, `docs/img/` | drawn from the results file only |
| 10 | `docs/eval.md` v1 | `docs/eval.md` | every number matches the results file; main metric for Phase 5 written down |

Tasks 1 to 7 are the first pull request, 8 to 10 the second. `scripts/first_result.py` is removed in the second one, once the new charts replace its chart in the README.

## Risks

- **Wide intervals.** marshmallow has 49 commits with a caught bug and networkx 54. Some differences will stay unclear, and `eval.md` will say so rather than pick a winner. Blocks of 10 and 40 are run as well, to show that the choice of 20 does not decide a result.
- **networkx runs only covering test files for each bug.** Catches outside those files are not recorded, so on networkx policies based on coverage may look slightly better than they are. This goes into the threats to validity.
- **Coverage wins partly by construction.** Bugs are planted in changed lines, and the policy looks for tests that ran those lines. The write-up leads with the gap to the oracle and with new lines.
- **testmon on networkx is slow.** Each commit needs a full recorded run of about 2.5 minutes or more. If 15 commits take over two hours, networkx gets 5, and the report says so.

## Record of checks

Filled in as each check is done.

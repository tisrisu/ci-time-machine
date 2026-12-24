# Phase 4: Policies and backtest

Goal and "done when" list are in [phases.md](phases.md#phase-4-policies-and-backtest). This file is the task list and the record of checks.

## Measured before building (2026-12-23, dataset v2.0)

| Repo | Commits with a caught bug | Caught bugs | In the 10 largest commits | Tests s | Start-up s | Start-up share of a run |
|---|---|---|---|---|---|---|
| click | 120 | 1,468 | 43% | 0.8 | 1.8 | 74% |
| marshmallow | 49 | 353 | 65% | 0.3 | 2.3 | 90% |
| more-itertools | 158 | 1,643 | 29% | 8.6 | 1.5 | 15% |
| networkx | 122 | 2,223 | 44% | 126 | 19.5 | 13% |

Seconds and shares are medians per commit. The plan was first written with v1.1; the decisions below did not change with the new networkx numbers.

- **The planned main metric does not work on two repos.** The design counts pytest's start-up in the time budget and names "catch rate at 20% of time" as the main budget. On click and marshmallow, start-up alone uses more than 20%, so every policy would score zero.
- **A few commits hold most bugs.** Pooling all bugs would let ten marshmallow commits decide its result.
- **No gaps.** Every commit follows the previous one directly and has a clean baseline, so "the previous commit" is always in the dataset, apart from each repo's first.
- **History is thin on networkx.** Only 1,009 of its 2,223 caught bugs (45%) are in a file where an earlier commit had a caught bug. On the other three it is 89% or more, so `history` should do worst on networkx.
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

### Details settled while building

All but the last two were fixed before any new policy had been scored on v2.0.

- **A test time recorded as 0 counts as 0.25 ms.** pytest rounds to a millisecond, and half of click's tests, 78% of marshmallow's, 84% of more-itertools' and 33% of networkx' are recorded as 0. Left at zero, any number of them would be free.
- **Changed lines come from the git diff.** The Phase 2 backtest used the lines of the planted bugs, which a real CI does not know.
- **Ties are broken by earlier durations.** The Phase 2 backtest used the commit's own.
- **A policy orders the tests that passed both clean runs.** "Suite order" is the order of test ids, because the dataset does not record the real order.
- **A commit's change is everything since the last commit the dataset knows.** Only commits with a caught bug are scored.
- **`history` weighs each test by its share of the earlier catches in the changed files,** and a catch counts half after 50 commits.
- **Difficulty is the number of tests that catch a bug:** 1 to 5, 6 to 20, 21 to 100, over 100.
- **Resampling blocks wrap around (changed after the first full run).** With blocks that stop at the ends, the first and last commits are drawn too rarely. On marshmallow the resamples averaged 73% for a score of 79%, and the score lay outside its own interval. Blocks now run on from the last commit to the first, so every commit is drawn equally often. Scores do not change, only intervals.
- **A block is at most a quarter of the commits (changed when the splits were first read).** Some groups have fewer commits than a block. Wrapped blocks then cover every commit each time and the interval has no width: networkx bugs that over 100 tests catch showed "39.9% (39.9 to 39.9%)" from 17 commits. marshmallow, with 49 commits, now uses blocks of 12.
- **For the testmon comparison, `coverage` "chooses" the new tests and those that ran a changed line.** The policy ranks and has no cut-off of its own.
- **networkx gets 5 commits in the testmon comparison, run with 4 workers.** Even so, recording one commit takes about 8 minutes, so 15 commits would take well over two hours.
- **testmon runs with `--testmon-forceselect` (added after a first run).** click's settings contain `-m`, which makes testmon run everything. The first results showed it choosing all but 3 tests on 8 of 15 click commits.
- **Tests that are skipped on the machine doing the comparison do not count, nor do bugs only they catch.** The dataset was built on Linux and testmon ran on Windows, where click's editor and pager tests are skipped. In the first run that looked like testmon missing every bug on two commits.

## Tasks

| # | Task | Files | Check |
|---|---|---|---|
| 1 | `Past` and `Change` views, DuckDB loader | `src/ctm/replay.py` | same data as the old loader on the click dataset; memory and time for all four repos noted |
| 2 | Policies: `all`, `random`, `fastest-first`, `name-match`, `coverage`, `history`, `coverage-oracle` | `src/ctm/policies.py` | a small example with one right answer for each |
| 3 | Import graph per commit, and the `import-graph` policy | `src/ctm/imports.py` | relative, star and package imports; a cycle; a file that does not parse |
| 4 | Metrics on both clocks: catch rate at 5, 10, 20, 30, 50%, APFD-c, time to first catch, missed commits | `src/ctm/metrics.py` | values worked out by hand |
| 5 | Paired circular block bootstrap, block length 20, 2,000 resamples, fixed seed | `src/ctm/metrics.py` | same seed, same interval; a planted difference is found, no difference is not |
| 6 | Engine, splits (repo, line kind, difficulty), `ctm backtest <folder>` | `src/ctm/backtest.py`, `src/ctm/cli.py` | reproduces the Phase 2 click numbers: 68, 58 and 34% |
| 7 | Leak guards in CI: future rows, own labels, own durations, commit order | `tests/test_leaks.py` | each guard fails when its leak is planted |
| 8 | testmon comparison, 15 commits per repo | `scripts/compare_testmon.py` | overlap per repo, with the commits it could not run |
| 9 | Charts with the oracle line, and the new-versus-modified chart | `scripts/eval_charts.py`, `docs/img/` | drawn from the results file only |
| 10 | `docs/eval.md` v1 | `docs/eval.md` | every number matches the results file; main metric for Phase 5 written down |

Tasks 1 to 7 are the first pull request, 8 to 10 the second. `scripts/first_result.py` was removed in the second one, when the new chart replaced its chart in the README.

## Risks

- **Wide intervals.** marshmallow has only 49 commits with a caught bug. Some differences there will stay unclear, and `eval.md` will say so rather than pick a winner. Blocks of 10 and 40 are run as well, to show that the choice of 20 does not decide a result.
- **networkx runs only covering test files for each bug.** Catches outside those files are not recorded, so on networkx policies based on coverage may look slightly better than they are. This goes into the threats to validity.
- **Coverage wins partly by construction.** Bugs are planted in changed lines, and the policy looks for tests that ran those lines. The write-up leads with the gap to the oracle and with new lines.
- **testmon on networkx is slow.** Each commit needs a full recorded run of about 2.5 minutes or more. If 15 commits take over two hours, networkx gets 5, and the report says so.

## Record of checks

Tasks 1 to 7, 2026-12-23, on dataset v2.0 unless stated otherwise.

| Check | Result |
|---|---|
| Same data as the old loader (click, Phase 2 dataset) | Same: 112 commits, 141,138 test rows, 1,215 caught bugs |
| Phase 2 click numbers: 68, 58, 34% | Reproduced for `random` (58.4%) and `all` (34.0%), and for `coverage` with the Phase 2 rules (67.5%) |
| `coverage` with the new rules on the same data | 76.1%. Closing the two leaks changes 67.5 to 66.3%; putting new tests first adds the rest |
| Leak guards | Four guards pass on the real replay, and each fails on its planted leak (five leaks) |
| Time and memory, all four repos | 2 minutes 3 seconds, at most 952 MB of memory |
| Same results from a second run | Yes, `results.json` is byte-identical in a test, and all scores were equal before and after the replay was made faster |
| Scores outside their own interval | None; 21 with the first resampling method |
| Hostile dataset | Repo names, commit hashes and line numbers from a dataset are checked before use; each check was seen to fail with its guard off |
| Test suite | 241 passed, 1 skipped, 0 failed; 98% coverage |

Tasks 8 to 10, 2026-12-24.

| Check | Result |
|---|---|
| testmon comparison | 49 of 50 commits compared; on one click commit every bug needs a test that Windows skips |
| A rerun without a change | testmon chooses no test, so what it chooses comes from the commit |
| A broken testmon run | Reported as an error and not as an empty choice; seen to fail before the guard |
| Security review of the comparison script | Three findings, all fixed: commits must be on the project's own branch, package versions are fixed, secrets are not passed to the tests |
| Charts and tables | Drawn from `docs/eval-data` only; `tests/test_eval_doc.py` fails when a table in `eval.md` differs from the data |
| Main measure for Phase 5 | Written down in `eval.md` before the ranker exists |
| Test suite | 260 passed, 1 skipped, 0 failed; 98% coverage |

The results are in [eval.md](../eval.md).

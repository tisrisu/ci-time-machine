# Which tests should run first?

A backtest of seven ways to order a test suite, on dataset v2.0: 449 commits of four Python projects with 5,687 planted bugs that at least one test catches. Each ordering sees only what a CI system would have known at that commit.

## The short answer

- **Run first the tests that ran the changed lines in the previous commit (`coverage`).** In the first 20% of test time it finds 96.5% of a commit's bugs (95% interval 95.3 to 97.6%). The usual order finds 49.1%, a random order 70.2%.
- **A learned ranker is not clearly better.** On the last 70% of the commits it is 0.47 points ahead of `coverage`, with an interval from 0.78 behind to 1.76 ahead. A simple rule, `affected`, does as well as the ranker. `coverage` stays the default.
- **There is little left to gain on this measure.** `coverage-oracle`, which cheats by using the commit's own coverage, reaches 97.3%. An order that knows the answers gets 99.5% on the last 70% of the commits, where `coverage` gets 97.6%.
- **What is missing is in brand-new lines.** There `coverage` finds 95.4% and the oracle 97.3%. On modified lines the two are level (97.0 and 96.8%).
- **On two projects you do not need coverage at all.** On more-itertools and networkx, `fastest-first` does as well, and it needs only the last run's timings.
- **On short suites, ordering saves almost nothing.** On click and marshmallow, pytest's start-up takes 74 and 90% of a run. No ordering finds anything in the first 20% of the full run. With start-up counted, `coverage` and `fastest-first` are level overall.

![Planted bugs caught against the share of time spent, for every policy, with and without start-up](img/eval-budget.svg)

## Results

Every commit counts the same within a project, and every project the same overall. Brackets hold 95% intervals.

| Policy | Caught at 20% of test time | APFD-c, test time | Caught at 20% of full time | APFD-c, full time |
|---|---|---|---|---|
| all | 49.1% (43.7% to 54.2%) | 67.2% (63.8% to 70.5%) | 7.9% (5.3% to 10.8%) | 35.0% (31.5% to 38.0%) |
| random | 70.2% (65.7% to 74.6%) | 80.5% (78.1% to 82.8%) | 21.5% (17.7% to 24.9%) | 42.1% (39.8% to 44.2%) |
| fastest-first | 85.1% (81.0% to 88.8%) | 91.7% (89.9% to 93.6%) | 41.1% (34.0% to 46.9%) | 50.8% (48.0% to 53.0%) |
| name-match | 87.1% (83.8% to 90.4%) | 92.2% (90.5% to 93.9%) | 39.6% (32.7% to 45.3%) | 50.2% (47.5% to 52.4%) |
| import-graph | 84.9% (81.2% to 88.3%) | 91.7% (89.9% to 93.4%) | 38.3% (31.0% to 44.1%) | 50.0% (47.3% to 52.2%) |
| history | 77.8% (74.3% to 81.2%) | 84.0% (81.4% to 86.5%) | 29.1% (24.2% to 33.9%) | 43.0% (40.7% to 45.6%) |
| coverage | 96.5% (95.3% to 97.6%) | 97.4% (96.5% to 98.2%) | 41.6% (34.5% to 47.2%) | 51.9% (49.3% to 54.1%) |
| coverage-oracle | 97.3% (96.3% to 98.2%) | 98.1% (97.3% to 98.8%) | 42.3% (35.0% to 48.0%) | 52.5% (49.9% to 54.6%) |

APFD-c is one number for the whole curve: 100% would mean that every bug is found at once, and about 50% is what luck gives when a single test catches each bug.

At other budgets, counting test time only. The last two columns show how often a policy found none of a commit's bugs, and the result when every bug counts the same instead of every commit.

| Policy | 5% | 10% | 20% | 30% | 50% | No bug caught at 20% | By bug at 20% |
| --- | --- | --- | --- | --- | --- | --- | --- |
| all | 20.8% | 28.4% | 49.1% | 57.9% | 73.4% | 40.9% | 52.2% |
| random | 44.8% | 57.1% | 70.2% | 77.7% | 85.1% | 16.6% | 72.4% |
| fastest-first | 74.8% | 80.0% | 85.1% | 90.5% | 93.9% | 8.3% | 90.5% |
| name-match | 77.8% | 83.0% | 87.1% | 90.1% | 94.6% | 6.5% | 89.2% |
| import-graph | 73.4% | 78.7% | 84.9% | 88.6% | 95.1% | 8.4% | 88.5% |
| history | 65.8% | 70.3% | 77.8% | 81.4% | 85.3% | 14.7% | 77.8% |
| coverage | 92.1% | 93.9% | 96.5% | 97.6% | 97.9% | 1.6% | 93.9% |
| coverage-oracle | 93.9% | 95.6% | 97.3% | 98.1% | 98.6% | 0.9% | 94.8% |

### By project

![Bugs caught in the first 20% of test time in each project, with intervals](img/eval-repos.svg)

| Policy | click | marshmallow | more-itertools | networkx |
| --- | --- | --- | --- | --- |
| all | 46.3% (41.0% to 51.7%) | 63.7% (55.3% to 72.4%) | 51.7% (34.7% to 66.6%) | 34.7% (27.7% to 42.3%) |
| random | 76.5% (71.0% to 81.4%) | 74.1% (59.5% to 86.4%) | 61.1% (51.7% to 69.8%) | 69.2% (65.4% to 73.3%) |
| fastest-first | 80.6% (74.3% to 86.4%) | 65.8% (51.3% to 79.0%) | 96.3% (93.0% to 99.0%) | 97.7% (95.6% to 99.5%) |
| name-match | 83.6% (78.5% to 89.0%) | 78.9% (68.6% to 89.9%) | 95.0% (92.8% to 97.1%) | 90.9% (87.2% to 95.0%) |
| import-graph | 85.9% (80.2% to 91.4%) | 70.2% (57.6% to 81.2%) | 96.9% (94.8% to 99.0%) | 86.5% (81.2% to 91.3%) |
| history | 89.2% (85.1% to 93.0%) | 84.0% (77.0% to 89.5%) | 57.3% (47.0% to 68.1%) | 80.5% (74.6% to 86.3%) |
| coverage | 95.3% (93.5% to 97.2%) | 97.4% (94.2% to 99.7%) | 95.7% (93.3% to 98.0%) | 97.6% (95.3% to 99.6%) |
| coverage-oracle | 95.4% (93.7% to 97.2%) | 97.2% (94.6% to 99.3%) | 97.4% (95.5% to 99.2%) | 99.2% (97.5% to 100.0%) |

How far `coverage` is ahead of each policy, in percentage points. An interval that includes zero means no clear difference.

| `coverage` minus | overall | click | marshmallow | more-itertools | networkx |
| --- | --- | --- | --- | --- | --- |
| all | 47.4 (42.3 to 52.6) | 49.0 (43.8 to 54.6) | 33.6 (23.3 to 42.7) | 44.0 (29.8 to 60.1) | 63.0 (54.9 to 70.2) |
| random | 26.3 (21.6 to 31.1) | 18.7 (13.8 to 24.5) | 23.3 (8.7 to 39.4) | 34.7 (26.5 to 43.6) | 28.4 (24.2 to 32.7) |
| fastest-first | 11.4 (8.1 to 15.0) | 14.7 (10.1 to 20.1) | 31.6 (20.1 to 44.4) | -0.6 (-2.9 to 2.0) | 0.0 (-1.7 to 1.2) |
| name-match | 9.4 (6.1 to 12.7) | 11.6 (7.3 to 16.0) | 18.5 (6.9 to 29.6) | 0.7 (-0.9 to 2.6) | 6.7 (2.4 to 10.1) |
| import-graph | 11.6 (8.6 to 14.9) | 9.4 (4.5 to 14.6) | 27.2 (17.4 to 38.9) | -1.2 (-3.7 to 1.1) | 11.2 (6.6 to 15.9) |
| history | 18.7 (15.2 to 22.5) | 6.0 (2.2 to 9.9) | 13.4 (5.8 to 21.8) | 38.4 (28.9 to 47.9) | 17.1 (10.7 to 23.9) |

`coverage` beats every other policy clearly on click and marshmallow. On networkx it beats all but `fastest-first`. On more-itertools, `fastest-first`, `name-match` and `import-graph` are all level with it.

### New lines against modified lines, and easy bugs against hard ones

![Bugs caught in brand-new and in modified lines, for every policy](img/eval-line-kind.svg)

Overall catch rate at 20% of test time. The number of bugs is in brackets. "1-5 tests" are the bugs that only one to five tests catch.

| Policy | new (3,380) | modified (2,307) | 1-5 tests (2,990) | 6-20 tests (1,251) | 21-100 tests (860) | over 100 tests (586) |
| --- | --- | --- | --- | --- | --- | --- |
| all | 50.4% | 50.3% | 38.1% | 54.5% | 77.8% | 76.6% |
| random | 69.3% | 73.0% | 48.5% | 88.2% | 100.0% | 100.0% |
| fastest-first | 87.1% | 82.4% | 77.6% | 87.6% | 90.4% | 94.8% |
| name-match | 89.4% | 86.5% | 80.3% | 87.7% | 93.1% | 97.4% |
| import-graph | 86.3% | 82.5% | 76.8% | 85.4% | 94.1% | 98.3% |
| history | 80.3% | 72.6% | 68.7% | 82.9% | 78.2% | 94.7% |
| coverage | 95.4% | 97.0% | 92.9% | 95.4% | 98.3% | 99.7% |
| coverage-oracle | 97.3% | 96.8% | 93.5% | 97.0% | 99.0% | 100.0% |

- **Bugs that few tests catch decide the ranking.** When over 20 tests catch a bug, a random order finds it in time too. With one to five, random finds 48.5% and `coverage` 92.9%.
- **`coverage` cannot see new lines, yet loses little there.** New code usually comes with new tests, which run first, or sits next to lines that old tests ran.
- Some of these groups are small. more-itertools has only 3 commits with a bug in the "21-100 tests" group.

## Where each policy fails

- **`coverage`**: when nobody ran the changed lines before. A commit that only changes function signatures, or adds lines inside a function, can leave it with nothing to go on; see the comparison with testmon.
- **`fastest-first`**: when the tests that matter are slow. On marshmallow it finds 65.8%, less than a random order on average, though that difference is not clear.
- **`name-match`**: when file names do not match. It needs `test_x.py` for `x.py`. It needs nothing but the file names, and overall it is level with `fastest-first`.
- **`import-graph`**: when everything imports everything. On marshmallow most tests import the whole package, so distance says little.
- **`history`**: when bugs move around. On more-itertools every caught bug is in one of two large files, so the tests that caught a file's last bugs say little about the next: 57.3%, no better than random.
- **`all`**: when the test that matters sits late in the alphabet. A random order does better on average on every project, and clearly so on click and networkx.

## Compared with pytest-testmon

testmon is the usual tool for running only affected tests. It selects tests; it does not rank them. On evenly spread commits, real testmon 2.4.2 recorded the previous commit and then chose tests for the commit. `coverage` has no cut-off, so its choice here is every test it has a reason to put first: new tests and tests that ran a changed line.

| Repo | Commits | Same choice (Jaccard) | Tests chosen: testmon | coverage | Test time: testmon | coverage | Bugs caught: testmon | coverage |
|---|---|---|---|---|---|---|---|---|
| click | 14 of 15 | 48% | 62% | 36% | 59% | 37% | 100% | 100% |
| marshmallow | 15 of 15 | 31% | 39% | 11% | 47% | 16% | 100% | 86% |
| more-itertools | 15 of 15 | 34% | 44% | 1% | 33% | 5% | 100% | 100% |
| networkx | 5 of 5 | 40% | 4% | 1% | 6% | 1% | 100% | 100% |

- **testmon chooses more.** In 48 of 49 commits it chose every test that `coverage` did, and usually many others. 44% of the extra tests are in a test file that the commit changed.
- **The extra tests matter now and then.** testmon caught every bug in 49 of 49 commits, `coverage` in 45. In 2 marshmallow commits `coverage` caught none.
- **The reason is what counts as changed.** testmon works with whole functions, `coverage` with exact lines. When a commit changes a function's signature, or adds lines inside a function, no earlier test ran the exact lines that are new, but many ran the function. "Tests that ran any line of a changed function" is therefore the first idea to try in Phase 5. The [next section](#does-a-learned-ranker-do-better) has the result.
- **This compares choices, not order.** Both columns of bugs caught count the whole choice, however long it takes. As a ranking, `coverage` still runs every other test afterwards, so it misses nothing in the end.

Some limits. The comparison ran on Windows, while the dataset was built on Linux; tests that Windows skips are left out on both sides, and so are bugs that only those tests catch. One click commit had no other bugs. networkx has 5 commits, because recording one takes many minutes. testmon ran with `--testmon-forceselect`: click's own settings contain `-m`, and without that option testmon then runs the whole suite.

## Does a learned ranker do better?

Not clearly. **`coverage` stays the default.** Two candidates could have replaced it:

- **`ranker`**, a LightGBM model that scores each test from five groups of features: coverage, imports, names, durations and the size of the change. For each project it was trained on the other three, because a new user has no planted bugs to train on.
- **`affected`**, a rule of a few lines, taken from the comparison with testmon above: first the tests that ran a changed line, then those that ran a changed function, then a changed file.

The rule for the decision was [fixed beforehand](#the-measure-for-phase-5): a candidate replaces `coverage` only if the whole 95% interval of its lead at 20% of test time lies above zero. Neither does. Leads are in percentage points, over the last 70% of each project's commits, 316 in all:

|  | Caught at 20% of test time (decides) | APFD-c, test time |
| --- | --- | --- |
| affected against coverage | +0.67 (-0.02 to 1.56) | +0.66 (0.11 to 1.43) |
| ranker against coverage | +0.47 (-0.78 to 1.76) | +0.43 (-0.23 to 1.24) |
| ranker-own against coverage | -1.76 (-4.66 to 0.65) | -0.36 (-1.75 to 0.86) |
| ranker-own-history against coverage | -1.44 (-4.00 to 0.39) | -0.22 (-1.31 to 0.77) |
| ranker against affected | -0.20 (-1.13 to 0.62) | -0.23 (-0.54 to 0.03) |

![How far each candidate is ahead of coverage, with intervals](img/eval-ranker.svg)

- **`affected` misses by a hair,** and it is clearly ahead on APFD-c. That measure was fixed as the second one, which does not decide. `affected` needs no model and is the one to test again on new commits.
- **The ranker does no better than `affected`.** Machine learning adds nothing here that a rule of a few lines does not.
- **There was little to win.** `coverage` misses a bug on only 26 of the 316 commits. `affected` does better than it on 10 commits and worse on 4, the ranker better on 14 and worse on 10.

Caught at 20% of test time. `answers-known` is an order that knows which tests catch the bugs, so nothing can beat it by much:

| Policy | overall | click | marshmallow | more-itertools | networkx | without networkx |
| --- | --- | --- | --- | --- | --- | --- |
| coverage | 97.6% | 96.1% | 99.6% | 96.9% | 97.8% | 97.6% |
| affected | 98.3% | 95.6% | 99.5% | 98.1% | 100.0% | 97.7% |
| ranker | 98.1% | 96.5% | 97.7% | 98.2% | 100.0% | 97.5% |
| ranker-own | 95.9% | 95.4% | 89.9% | 98.2% | 100.0% | 94.5% |
| ranker-own-history | 96.2% | 95.1% | 92.6% | 98.2% | 98.8% | 95.3% |
| coverage-oracle | 98.4% | 96.8% | 99.0% | 97.9% | 100.0% | 97.9% |
| answers-known | 99.5% | 100.0% | 100.0% | 98.2% | 100.0% | 99.4% |

- **On more-itertools and networkx the ranker reaches the maximum,** and so does `affected`, or nearly. The losses are on click and marshmallow. marshmallow has 35 commits here, and the ranker's loss there comes from two of them.
- **Most of the lead comes from networkx,** whose bugs were only run against the test files that cover them, which favours orders based on coverage. Without it, `affected` is level with `coverage` and the ranker slightly behind.
- **Training on a project's own past is worse,** with (`ranker-own-history`) or without (`ranker-own`) the bugs its tests caught before. At the start there are only 14 to 47 commits to learn from.

The ranker with one group of features left out. These differences are small and were not tested, so they only describe:

| Model | overall | click | marshmallow | more-itertools | networkx | without networkx |
| --- | --- | --- | --- | --- | --- | --- |
| ranker | 98.1% | 96.5% | 97.7% | 98.2% | 100.0% | 97.5% |
| ranker without change | 98.7% | 97.0% | 99.5% | 98.2% | 100.0% | 98.2% |
| ranker without coverage | 92.1% | 90.1% | 80.5% | 98.2% | 99.5% | 89.6% |
| ranker without imports | 98.6% | 97.0% | 99.3% | 98.2% | 100.0% | 98.1% |
| ranker without names | 98.3% | 97.3% | 97.9% | 98.2% | 100.0% | 97.8% |
| ranker without time | 98.7% | 97.5% | 99.2% | 98.2% | 100.0% | 98.3% |

Without coverage the ranker loses 6 points. Without any one of the others it does no worse. Picking the best of these rows now would be choosing by the answers, so none of them counts as a result.

**How it was kept fair.** The settings were picked on the first 30% of commits, never on the project being tested, and [committed](../config/ranker.json) before the last 70% were scored, once. Tests in CI scramble the answers that a model must not see and check that no order changes. [plan/phase-5.md](plan/phase-5.md) has the details.

## How it was measured

- **Planted bugs.** Small faults were put into the changed lines of each commit, one at a time, and the suite was run to see which tests catch each one. [dataset.md](dataset.md) describes this.
- **No look-ahead.** A policy gets the results of earlier commits, the diff, the source tree and the test list. It never gets the commit's own results. Tests in CI check this: noise in later commits, in the commit's own bugs and coverage, or in its own durations must not change any order. Each check was seen to fail on a planted leak.
- **Two clocks.** *Test time* adds up the tests' own durations and compares orderings. *Full time* also counts start-up and says what a user would save.
- **New tests go first** in every policy except `all` and `random`.
- **Intervals.** Commits are resampled 2,000 times in blocks of 20 neighbours, because neighbouring commits are alike. A block is at most a quarter of the commits. Two policies are compared commit by commit.
- **Times recorded as zero** count as 0.25 ms, since pytest rounds to a millisecond.

The policies, their exact rules and every check are in [plan/phase-4.md](plan/phase-4.md).

## What could be wrong

- **Planted bugs are not real bugs.** They are small, and they sit in changed lines, so a policy that looks for tests of changed lines wins partly by construction. The gap to the oracle says more than the 96.5%. Phase 9 repeats the test on real failures.
- **Four projects, all libraries in pure Python.** Nothing here speaks for web applications, or for suites with databases or browsers.
- **networkx may flatter `coverage`.** To save time, each networkx bug was run only against the test files that cover it. A catch elsewhere was not recorded.
- **marshmallow has only 49 commits with a caught bug.** Its intervals are wide.
- **The usual order is a guess.** The dataset does not record it, so `all` runs tests in the order of their names, which is close.
- **Bugs that made the suite hang or crash are left out**, because nobody knows which test would have caught them.
- **The last 70% of the commits were not untouched.** The older policies had been scored on them before, and the idea behind `affected` came from a comparison that used some of them. The ranker and `affected` themselves had never been scored there.
- **The way of making intervals changed twice after the first results were seen.** The first version gave intervals that missed their own score, and one that called a handful of commits certain. No score changed. The choice of block length does not touch the main result: `coverage` is ahead overall with blocks of 10, 20 and 40.

## The measure for Phase 5

Fixed here, before the learned ranker exists:

- **Main measure:** catch rate at 20% of test time, mean of the four projects. **Second:** APFD-c on test time. Full-time numbers stand next to both.
- **The ranker must beat `coverage`,** the best policy that can be used in practice. It counts as better only if the 95% interval of the difference, with blocks of 20, lies above zero.
- **There is not much room:** 0.8 points between `coverage` and the oracle at 20%. The oracle is not a maximum, but if the ranker is only level, the report will say so. The places to look are brand-new lines, bugs that few tests catch, and changes to lines nobody ran before.
- **Dataset v2.0** stays fixed for this comparison.

Added after the result: the oracle was the wrong yardstick for the room. It knows which tests run the changed lines, not which ones catch the bugs. An order that knows the answers is 1.9 points ahead of `coverage` on the scored commits.

## Do it yourself

```
uv run ctm backtest <dataset folder>
uv run python scripts/compare_testmon.py <dataset folder> --repo click
uv run --group ranker ctm backtest <dataset folder> --part held-out --ranker config/ranker.json
uv run --group report python scripts/eval_charts.py docs/eval-data
```

The first takes about two minutes, the third about ten. The last one draws the charts and prints the tables on this page from the files in [eval-data](eval-data).

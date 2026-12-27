# Phase 5: Learned ranker

Goal and "done when" list are in [phases.md](phases.md#phase-5-learned-ranker). This file is the task list and the record of checks.

## Measured before building (2026-12-24, dataset v2.0)

Only on the first 30% of each repo's commits, which the design sets aside for tuning. The other 70% were not looked at for this.

Catch rate at 20% of test time, then APFD-c on test time, in percent:

| Order | click (36 commits) | marshmallow (14) | more-itertools (47) | networkx (36) | Mean |
|---|---|---|---|---|---|
| `coverage` | 93.3 / 93.4 | 91.7 / 93.4 | 93.0 / 95.8 | 97.2 / 97.8 | 93.8 / 95.1 |
| Coverage in tiers, per second | 94.1 / 95.9 | 91.3 / 94.4 | 96.3 / 98.5 | 97.2 / 97.8 | 94.7 / 96.6 |
| `coverage-oracle` | 92.2 / 93.0 | 92.7 / 94.8 | 96.3 / 98.5 | 97.2 / 97.8 | 94.6 / 96.0 |
| Answers known | 100 / 99.9 | 100 / 99.9 | 99.4 / 99.6 | 100 / 100 | 99.8 / 99.9 |

"In tiers, per second": tests that ran a changed line, then tests that ran a changed function, then tests that ran a changed file, then the rest by speed. Within a tier, most lines per second first.

- **The oracle is not the ceiling.** It knows which tests run the changed lines, not which ones catch the bugs. An order that knows the answers gets nearly everything. `eval.md` calls the gap to the oracle "what is left to gain"; that needs correcting.
- **A simple rule already beats `coverage` here,** by 0.9 and 1.5 points. No intervals were computed, and several rules were tried on these commits, so this is a lead and not a result.

The room on the commits that will be scored was then taken from the published Phase 4 scores of `coverage`, without scoring anything new:

| Last 70% of commits | click | marshmallow | more-itertools | networkx | Mean |
|---|---|---|---|---|---|
| Commits | 84 | 35 | 111 | 86 | 316 in all |
| `coverage`, catch rate at 20% | 96.1 | 99.6 | 96.9 | 97.8 | 97.6 |
| Commits where it misses a bug | 15 | 1 | 5 | 5 | 26 in all |

- **At most 2.4 points can be gained,** less than half of the room on the first 30%. marshmallow can add almost nothing.
- **A gain can be shown, but only by a ranker that spoils little.** In a simulation, repairing half of the misses gives a clear win every time. If the ranker also loses 30 points on 2% of the commits that `coverage` gets right, a clear win falls to one time in five. Changing as little as possible matters as much as repairing.

## Decisions

- **The verdict fixed in `eval.md` stays as it is:** the ranker is better than `coverage` if the paired 95% interval (blocks of 20) of the difference in catch rate at 20% of test time lies above zero, on the mean of the four repos. APFD-c is reported next to it and does not decide.
- **The deciding model is trained on the other three repos, with deployable features only.** A user of the Action has no planted bugs to train on, so a model trained on their own repo cannot be shipped. `phases.md` did not say which model decides.
- **What ships.** `affected`, the simple rule from the table above, is a candidate too. A candidate qualifies if it is clearly better than `coverage`, by the same test. If both qualify, the ranker ships only if it is also clearly better than `affected`. If one qualifies, that one ships; if none does, `coverage` ships.
- **Only the last 70% of each repo's commits are scored,** once, for all policies.
- **`affected` is frozen now, and stays out of the normal backtest until that run.** The backtest scores every registered policy on every commit, so registering it early would show its results before the ranker is tuned.
- **Tuning never touches the repo being tested.** For each tested repo, settings are picked on the first 30% of the other three. That makes four sets of settings, from one grid of at most 20 combinations written down beforehand.
- **What the model learns is one of the tuned settings:** a test's share of the commit's bugs, either with every bug counted the same or with each bug divided by the number of tests that catch it. The second favours the only test that catches a hard bug. The other settings are sorting by score or by score per second, how many top places the training looks at (LightGBM's default is 30), and the size of the trees.
- **Models trained on a repo's own past are reported as well,** walk-forward, retrained every 20 commits, with the settings of that repo's fold, with and without planted-bug history. They do not decide.
- **New tests still go first,** as in every other policy.
- **Not all tests are used for training.** networkx has 1.2 of the 1.5 million (commit, test) pairs and up to 10,337 tests per commit. Training keeps every catching test and a fixed random sample of the others, and every repo weighs the same. Scoring always ranks every test.
- **On networkx a test counts as "did not catch" only if its file was run.** Each networkx bug ran only against the test files that cover it. Taking the others as misses would teach the model that tests without coverage never catch anything.
- **New dependency: LightGBM 4.7** (brings numpy, scipy and narwhals), in its own group `ranker`, so that the dataset tools do not need it. It has wheels for Linux, macOS and Windows.

## Features

| Group | Features | Deployable |
|---|---|---|
| Coverage | changed lines run, as number and share; lines run in changed functions; lines run in changed files; how many tests ran the changed lines | yes |
| Imports | steps to the nearest changed file; imports it at all | yes |
| Names | match level and shared folders, as in `name-match` | yes |
| Time | seconds on the previous commit; rank among the commit's tests | yes |
| Change | changed lines; share of them that are new; changed files | yes |
| History | share of earlier planted bugs caught in the changed files, with decay; commits since the last catch | no |

The design also lists the history of real CI failures. The dataset has none, so it is left out until Phase 9 looks at real bugs. The kind of planted bug is never a feature.

## Tasks

| # | Task | Files | Check |
|---|---|---|---|
| 1 | Changed functions in `Change`, read from the source at the commit | `src/ctm/replay.py` | nested functions, decorators, a changed signature, a file that does not parse |
| 2 | `affected`, and an order that knows the answers as a reference line | `src/ctm/policies.py` | small examples with one right answer; reproduces the table above on the tuning commits |
| 3 | Backtest on a chosen part of the commits; `affected` can only be scored on the first 30% until task 8 | `src/ctm/backtest.py` | scores of the old policies on all commits unchanged; scoring a candidate on later commits is refused |
| 4 | Features | `src/ctm/features.py` | worked out by hand on a small example |
| 5 | Leak guards for the features and for the training data | `tests/test_leaks.py` | features for commit k are the same from a dataset cut off after k; each guard fails when its leak is planted |
| 6 | Training: leave one repo out, and walk-forward | `src/ctm/ranker.py` | same seed, same model; no commit of the tested repo in its training data; a planted pattern is learned, noise is not |
| 7 | Tuning, then freeze the four sets of settings in one file | `config/ranker.json` | the file is committed before task 8 runs |
| 8 | One scoring run on the last 70% | `docs/eval-data/` | a second run gives the same file |
| 9 | `docs/eval.md` v2: results, decision, corrected "left to gain", and a table with one feature group left out at a time | `docs/eval.md`, README | tables match the data, as in Phase 4 |

Tasks 1 to 5 are the first pull request, 6 to 9 the second. The settings are committed separately, so that the history shows they came before the results.

## Risks

- **The ranker may not win.** `coverage` misses a bug on only 26 of the 316 scored commits. "Not clearly better" is a valid result and will be reported as one.
- **The last 70% are not untouched.** Phase 4 published the old policies' results on them. The idea of looking at changed functions came from the testmon comparison, and 34 of its 50 commits are among them. The new rule and the ranker have never been scored there.
- **A win speaks for these four repos.** The intervals say how sure we are about them, not about a fifth project. Results are shown for each repo, and the mean also without networkx, whose labels favour coverage.
- **The table of feature groups only describes.** Its differences will mostly be too small to be clear, so it gets no verdicts.
- **Planted bugs sit in changed lines,** which helps every coverage-based order, the ranker included. Phase 9 repeats the comparison on real bugs.
- **The Action would need LightGBM to run the model.** If the ranker wins by little, Phase 7 has to weigh that against a rule of a few lines.

## Record of checks

Tasks 1 to 5, 2026-12-27.

| Check | Result |
|---|---|
| `affected` as built against the table above | Same numbers for all four repos |
| `affected` on later commits | Not scored; a test fails if the normal backtest includes it |
| Old policies on all commits | Unchanged: all 544 scores and 1,680 comparisons |
| Features on the real data | Computed for all 449 commits; no value is missing without a reason |
| Leak guards | Five guards now also cover `affected` and every feature, and each fails on its planted leak (six leaks). New: a dataset that ends at a commit gives the same order and features for it |
| Security review | No way to inject input or run code. A changed line that looks like a diff header could confuse the diff parser; fixed. The old and the new parser read all 1,200 commits the same way |
| Test suite | 290 passed, 1 skipped, 0 failed; 98% coverage |

- **`imports it at all` is not a feature of its own.** A test without a way to a changed file has no number of steps, and LightGBM treats a missing value as its own case.
- **Leak guards for the training data** come with the training code, in task 6.

Tasks 6 and 7, 2026-12-27, before any scoring on the last 70%.

| Check | Result |
|---|---|
| Training | Same data, same model. A planted pattern is learned, scrambled answers are not |
| What a model may learn from | Scrambling the answers of the tested repo, of later commits (walk-forward) or of the last 70% (tuning) changes nothing; scrambling allowed answers does |
| Settings | 16 combinations, written in `src/ctm/ranker.py` before the first was tried. A second run gives the same file |
| Security review | No serious finding. Settings from outside the grid and a repo listed twice are now refused |
| Test suite | 310 passed, 1 skipped, 0 failed; 98% coverage |

The settings file is JSON, not YAML as first planned: Python reads it without another dependency.

What tuning showed, as catch rate at 20% of test time. Each row is the mean of the three repos the settings were picked on, so the rows overlap:

| Settings for | `coverage` | `affected` | Ranker, best of 16 |
|---|---|---|---|
| click | 94.0 | 94.9 | 94.7 |
| marshmallow | 94.5 | 95.9 | 95.4 |
| more-itertools | 94.1 | 94.2 | 93.3 |
| networkx | 92.7 | 93.9 | 92.8 |

- **The ranker is behind the simple rule on all four,** although its number is the best of 16 and so flattering. Here it learned from the first 30% of two repos; in the scoring run it learns from all commits of three.
- **Nothing was changed because of this.** The features, the grid and the rule for what ships stay as decided above.

Tasks 8 and 9, 2026-12-27. The settings were on GitHub (commit `e35b056`, 17:22) before the scoring run began (17:23).

| Check | Result |
|---|---|
| Scoring run on the last 70% | Run once for all policies; a second run gives the same file |
| `coverage` in this run against the table above | Same numbers for all four repos |
| Decision | `ranker` +0.47 (-0.78 to 1.76), `affected` +0.67 (-0.02 to 1.56) at 20% of test time. Neither interval lies above zero, so `coverage` ships |
| Other block lengths | Same decision with blocks of 10 and 40 |
| Test suite | 315 passed, 1 skipped, 0 failed; 98% coverage |
| `docs/eval.md` | A test compares its tables with the data, and another one checks the decision |

- **At most 1.9 points could be gained, not 2.4.** On more-itertools even the order that knows the answers gets only 98.2% in the first 20% of test time.
- **`affected` stays out of the normal backtest.** It did not qualify, and new commits are the fair place to test it again.

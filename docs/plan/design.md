# CI Time Machine: design

This is the full design. [phases.md](phases.md) says in what order it gets built, and [summary.md](summary.md) is the short version.

## 1. The problem

Every change to a codebase runs the test suite in CI. Big suites are slow, and teams pay for it twice: in waiting time and in runner minutes. The usual answers are guesses. Someone marks a few tests as "smoke", someone splits the suite by folder, someone turns on a test-selection tool and hopes it does not skip the one test that mattered.

Nobody can answer the real question before switching: if we had used this selection strategy for the last six months, how much time would we have saved, and how many bugs would have slipped through?

## 2. The idea

Replay history. Take a project's real commits, plant small bugs in exactly the lines each commit changed, run the full test suite to see which tests catch each bug, and save the result as a dataset. Then replay any test-selection strategy through that history in time order, never letting it see the future, and score it: share of test time used against share of planted bugs caught.

The same machinery ships as a GitHub Action. On each pull request it orders or selects tests using the strategy that won the backtest, and posts a short comment saying which tests matter for this change and why.

The method is borrowed from finance, where a trading strategy is backtested on past prices before real money goes in, with a strict rule against using tomorrow's price to decide today.

## 3. Goals and non-goals

Goals:

1. An open, reproducible dataset of planted bugs and the tests that catch them, for several real Python projects, that grows on a schedule.
2. A backtest engine that scores selection strategies fairly, with confidence intervals.
3. A learned ranker that is compared against strong simple baselines, and reported honestly whether it wins or not.
4. A GitHub Action that anyone can add to a Python repo, safe by default.
5. A public dashboard where anyone can explore the results, down to a single commit.
6. Everything runs at Rs 0, and anyone who forks the repo can rebuild everything.

Non-goals for v1:

- Languages other than Python, and test runners other than pytest.
- Hosted service, accounts, or a database server. Everything is files, CI and static pages.
- Flaky-test fixing. Flaky tests are detected and excluded from labels, not repaired.
- Replacing the full test suite. The Action never removes the full run from the main branch.

## 4. What the feasibility probe showed

A probe on `pallets/click` (December 2026, code not published) settled the riskiest questions before planning:

| Question | Result |
|---|---|
| Do recent commits still install with dependencies pinned to the commit date? | 50 of 50 (May to December 2026) |
| Do 2023 commits install? | 10 of 10 |
| Do 2020 commits install? | 0 of 10 on Python 3.13. Fixed by hand on one commit with Python 3.8 and `PYTHONPATH=src`: 281 passed |
| How many labelled bugs from 50 commits? | 362 planted, 243 caught by at least one test, 108 caught by none, 11 timed out |
| Is there room for selection? | A typical caught bug is caught by about 10 of roughly 2,600 tests. 64% are caught by 20 or fewer |
| Are suites stable? | No flaky tests seen across two runs per commit; one test failed on a clean commit |

Two lessons go straight into the design: the environment must be chosen by commit date (section 6), and mutants must not be capped too low per commit (section 7).

## 5. Architecture

```
            +-------------------+     +------------------+     +-----------------+
 git repo ->| history           |---->| environments     |---->| runner          |
            | commits, changed  |     | python by date,  |     | full suite,     |
            | lines, imports    |     | install chain    |     | junit, timings  |
            +-------------------+     +------------------+     +-----------------+
                                                                      |
            +-------------------+     +------------------+            v
            | mutator           |---->| labeller         |<-----------+
            | AST operators on  |     | which tests catch|
            | changed lines     |     | each mutant      |
            +-------------------+     +------------------+
                                              |
                                              v
                                   +----------------------+
                                   | dataset (Parquet)    |----> GitHub Release + Hugging Face
                                   +----------------------+
                                     |        |        |
                      +--------------+        |        +---------------+
                      v                       v                        v
            +------------------+    +------------------+     +--------------------+
            | policies         |--->| backtest engine  |---->| dashboard (static, |
            | baselines +      |    | walk-forward,    |     | DuckDB-WASM)       |
            | learned ranker   |    | metrics, CIs     |     +--------------------+
            +------------------+    +------------------+
                      |
                      v
            +------------------+    +------------------+
            | GitHub Action    |<---| LLM layer        |
            | advise/order/gate|    | log triage,      |
            +------------------+    | explanations     |
                                    +------------------+
```

Layers:

| Layer | Parts |
|---|---|
| Frontend | Static dashboard: Vite, React, TypeScript, DuckDB-WASM, Observable Plot |
| Backend | Python package and CLI `ctm`: history, environments, runner, mutator, labeller, policies, backtest |
| AI / ML | LightGBM ranker with walk-forward training; LLM layer for CI-log triage and PR explanations |
| Data | Parquet tables with a versioned schema, queried with DuckDB; published releases with a manifest of hashes |
| Infra | GitHub Actions matrix for dataset builds, scheduled incremental builds, GitHub Pages, the packaged Action |

## 6. Environments: installing old commits

The probe showed that install failures on old commits come from the toolchain, not the project. The resolver tries a chain of strategies and records which one worked:

1. **Python by date.** A table maps release dates to CPython versions. For a commit, pick the newest CPython that existed at the commit date and that the project's metadata allows (`requires-python`, classifiers, `tox.ini` envs). `uv python install` fetches it; uv caches interpreters, so this is cheap after the first time.
2. **Dependencies by date.** `uv pip install --exclude-newer <commit date>` so the resolver only sees packages that existed then.
3. **Install strategies, in order:**
   1. editable install of the project plus its test dependencies;
   2. if the build backend has no editable support (old setuptools), install only the dependencies and run with `PYTHONPATH` pointing at the source folder;
   3. if the project declares test requirements in a file (`requirements/tests.txt`, `requirements-dev.txt`), use them.
4. **Per-repo config** (`repos/<name>.toml`): test command, source folders, test folders, tests to always skip (network, slow markers), extra environment variables, timeout. This keeps repo-specific knowledge out of code.

Every attempt is recorded (strategy, Python version, seconds, error tail). The install rate over history is a reported metric, not a hidden assumption.

## 7. Mutants and labels

**Where.** Only in lines the commit changed, in source files (not tests), found from `git diff -U0 <first parent> <commit>`.

**Operators** (from the probe, extended):

| Operator | Example |
|---|---|
| Comparison swap | `a < b` to `a >= b`, `==` to `!=`, `is` to `is not`, `in` to `not in` |
| Boolean operator swap | `and` to `or` |
| Negation drop | `not x` to `x` |
| Arithmetic swap | `+` to `-`, `*` to `//` |
| Constant change | `True` to `False`, `n` to `n + 1`, `""` to `"x"` |
| Return value | `return x` to `return None` |
| Statement removal | a call statement replaced with `pass` |
| Argument drop | last argument of a call removed, when the call allows it |

Each mutant edits one node's text in place, so line numbers stay correct. Every mutant must parse. Duplicates (same resulting file) are dropped.

**Line kind.** Each mutant is tagged `new` (the line did not exist in the parent) or `modified` (it did, and changed). This matters: a strategy that uses last commit's coverage cannot know which tests run a brand-new line. Every result is reported for both kinds (section 11).

**Labels.** For each mutant the full suite runs once with JUnit output. A test "catches" a mutant if it fails on the mutant and passed in both baseline runs of that commit. Tests that differ between the two baseline runs are marked flaky for that commit and never count as catchers. Mutants caught by no test are kept (they measure suite weakness) but carry no label for selection. Mutants that time out are kept with status `timeout`.

**Determinism.** `PYTHONHASHSEED` is pinned. The mutant timeout is a multiple (default 3x, minimum 30 s) of that commit's baseline suite time, not a fixed number. Tests that fail on a clean commit or differ between baseline runs never count as catchers.

**Test identity.** A test is identified by its pytest node id. When a test file is renamed or moved (git rename detection), history follows it to the new id; parametrised tests keep their parameter id. Rules are written down and tested, because history features depend on them.

**Equivalent mutants.** Some mutants change nothing observable (for example `n` to `n + 1` in a value that is never read). Most of the "caught by none" group is expected to be these, so that number is reported as "not caught (equivalent or untested)", never as suite weakness.

**Difficulty.** A mutant caught by 1,000 tests is trivial for every strategy, random included. Results are also reported by difficulty band (caught by 1-5, 6-20, 21-100, over 100 tests), so easy mutants do not flatter weak strategies.

**Cap.** No hard cap below 200 per commit; above that, a seeded sample, so huge commits do not dominate. The cap and seed are in the dataset manifest.

**Known bias, stated up front.** Planted bugs are simpler than real ones and sit only in changed lines. Coverage-based strategies are favoured, because a test that executes a changed line is likely to catch a mutant in it. This is written into the methodology page and the eval report, and real failures are used as a separate check (section 12).

## 8. The dataset

Parquet tables, one folder per dataset version:

| Table | One row per | Key columns |
|---|---|---|
| `repos` | source repo | name, url, license, head commit, config hash |
| `commits` | commit | repo, sha, parent, date, author date, changed files, changed src lines, install strategy, python version, install ok |
| `tests` | test per commit | repo, sha, test id, file, duration seconds, baseline outcome run 1 and 2, flaky |
| `mutants` | mutant | repo, sha, mutant id, file, line, line kind (new or modified), operator, status, seconds, diff text |
| `kills` | (mutant, test) pair that caught | repo, sha, mutant id, test id |
| `coverage` | (commit, test, file) | per-test covered lines stored as compact line ranges, not one row per line; size measured in Phase 2 against a limit (under 50 MB per 100 commits) |
| `ci_logs` | failed CI job | repo, run id, job, log excerpt, label (for the LLM triage set) |

Commits are ordered by first-parent topology of the main branch, never by author date (rebased pull requests carry old author dates).

A `manifest.json` lists the schema version, tool version, per-repo commit range, mutant cap and seed, row counts, and SHA-256 of every file. Releases go to GitHub Releases (the build output) and to a Hugging Face dataset with a data card. Each source repo's license is recorded; mutant diffs are small derivatives of those repos and carry their license notice.

The dataset grows: a scheduled workflow adds new commits from each repo every week, as a new minor version.

## 9. Policies

A policy receives what a real CI system would know when a commit arrives, and returns an ordered list of tests. It is given:

- the commit's diff and changed lines;
- the commit's source tree (for static analysis);
- everything in the dataset from strictly earlier commits (outcomes, durations, kills, coverage);
- the previous commit's test durations.

It is never given the commit's own mutants, kills or test outcomes.

Policies in v1:

| Policy | Idea |
|---|---|
| `all` | Run everything in file order (the status quo) |
| `random` | Random order, seeded; the floor |
| `name-match` | Tests whose file or name matches changed module names first |
| `import-graph` | Tests that import changed modules, ranked by import distance |
| `coverage` | Tests that covered a changed line on the previous commit first (what pytest-testmon does) |
| `history` | Tests that caught mutants in the same files before, weighted by recency |
| `fastest-first` | Cheap tests first, a common real-world heuristic |
| `learned` | LightGBM ranker (section 10) |
| `coverage-oracle` | Tests that cover the changed lines on the commit itself. Not deployable (it uses the commit's own run); shown only as a ceiling so the gap to it is visible |

`coverage` uses the previous commit's coverage with line numbers remapped through the diff (a line moved down by an insertion keeps its identity). Without remapping, the policy would silently point at the wrong lines after any edit above them.

The `coverage` policy is checked against the real pytest-testmon on a sample of commits. testmon selects by function fingerprints rather than lines, so agreement is measured as the Jaccard overlap of the two selected sets.

## 10. The learned ranker

Features per (commit, test) pair, all computed only from information available at the commit:

- import distance from test to each changed module, and whether the test imports it at all;
- whether the test covered any changed line on the previous commit, and how many;
- name and path similarity between test and changed files;
- past catch rate of this test for mutants in each changed file, with time decay;
- days since the test last caught something;
- test duration from the previous commit;
- changed-line count and how many changed lines are new.

The mutant operator is never a feature: real CI does not know what kind of bug a change contains.

Two feature sets, kept apart on purpose:

- **Deployable**: import distance, previous coverage, name similarity, duration, and history of real CI failures. These exist on any user's repo, so this is the model the Action can ship.
- **Upper bound**: deployable plus history of planted-mutant catches. A user's repo has no planted mutants, so this model is reported only as a ceiling, never shipped.

Model: LightGBM LambdaRank, target = caught or not, grouped by commit. Training is walk-forward: for commit number k, the model is trained only on commits before k, retrained every 20 commits. Hyperparameters are tuned once on the first 30% of each repo's commits and then frozen; results are reported only on the remaining 70%. Cross-repo models (train on two repos, test on the third) are reported separately, because that is what a new user of the Action gets.

Ablations remove one feature group at a time. If the learned ranker does not beat the best baseline outside the confidence interval, the report says so, and the Action ships the best baseline instead. That outcome is acceptable; hiding it is not.

## 11. Backtest engine and metrics

For each commit in time order, each policy produces an ordering. The engine computes:

| Metric | Meaning |
|---|---|
| Catch rate at budget b | Share of labelled mutants caught when only the first b% of total suite time is run, for b in 5, 10, 20, 30, 50 |
| APFD-c | Cost-aware average percentage of faults detected: area under the catch-versus-time curve |
| Time to first catch | Seconds until the first catching test runs, as a share of full suite time |
| Missed commits | Share of commits with at least one labelled mutant where the budget caught none |

**Time accounting.** Test time is the JUnit duration plus a fixed per-run overhead (interpreter start, collection, session fixtures) measured per repo as full wall time minus the sum of test durations. Without it, small budgets on fast suites look far better than they are.

**Splits.** Every result is shown pooled, per repo, by line kind (new versus modified) and by difficulty band.

**Statistics.** The primary metric and budget (APFD-c, and catch rate at 20% of time) are written into `docs/eval.md` before the learned ranker is run, so they cannot be picked after seeing results. Comparisons between two policies use a paired bootstrap on the per-commit difference, resampling contiguous blocks of commits (moving-block bootstrap, block length 20) because neighbouring commits are related. A policy "beats" another only if the 95% interval of the difference excludes zero. Seeds fixed.

The Pareto chart plots time budget against catch rate for every policy.

**Leak guards.** Look-ahead can enter in more than one way, so each has its own guard:

| Leak | Guard |
|---|---|
| Future rows used by a policy | Leak test: future data replaced with noise must leave results unchanged; runs in CI |
| Features computed with future data | Feature test: every feature for commit k recomputed from a dataset cut at k must match |
| Hyperparameters tuned on all history | Tuned on the first 30% only, then frozen |
| Scaling or normalising over the whole dataset | Not used; LightGBM needs none, and the feature test would catch it |
| Ordering by author date | First-parent order only |
| Stale coverage line numbers | Remapped through the diff (section 9) |
| Repos chosen after looking at full results | Repos are chosen in Phase 1 on install rate and suite health only, before any policy runs |

**What the results are really about.** Planted bugs sit in changed lines, so tests that run those lines catch them, and coverage-style strategies win partly by construction. The interesting question is the gap: how close does each deployable strategy get to `coverage-oracle`, and how much worse is everything on brand-new lines, where last commit's coverage knows nothing? The write-up leads with that gap, not with a single "catches 91%" number.

## 12. Real failures as a second check

Planted bugs are the main ground truth; real failures check that conclusions transfer. For each repo:

1. List pull requests whose CI failed on a test step (GitHub API, public data).
2. Fetch `refs/pull/<n>/head`, rebuild the environment at that commit's date, run the suite, keep cases where the failure reproduces deterministically and is a test failure, not an install error.
3. Replay each policy on those commits and report how many real failures each would have caught within each budget.

The count may be small (tens per repo). It is reported as a sanity check, with the count, and never pooled with mutant results.

## 13. LLM layer

> The two uses below were dropped in Phase 6, see [phase-6.md](phase-6.md).

The LLM is optional everywhere. With no key, everything works and text comes from templates.

**Adapter.** One interface, providers tried in order: Groq, Gemini, OpenRouter free models, local Ollama, then off. Responses are cached on disk by prompt hash. Per-run call budget. Timeouts and rate-limit errors fall through to the next provider.

**Use 1: CI log triage.** Given the tail of a failed CI job log, classify it as `real-test-failure`, `flaky`, `infra` (network, runner, dependency download), or `lint/type`. This keeps the Action from treating an infra outage as a test signal, and it labels the `ci_logs` table.

- Eval set: up to 300 failed job logs from the chosen repos' public Actions history. GitHub keeps logs for at most 90 days, so the available count is measured first and the target set to what exists; if one repo has too few, logs from other active pytest projects are added. 100 are labelled by hand by the owner, blind to model output; the rest are labelled by the model and spot-checked.
- Compared against a keyword-rule baseline. Reported: accuracy, per-class precision and recall, cost in calls.

**Use 2: PR comment explanation.** The policy picks tests with numeric reasons (imports `core.py`, covered line 1581 last commit, caught 4 past bugs in this file). The LLM turns those into two or three plain sentences. A grounding check rejects any sentence that names a file, test or number not present in the reasons; on rejection the template text is used.

**Privacy.** By default no source code leaves the runner. The LLM sees file paths, test names, counts and the log tail only. Sending diff text is an explicit opt-in setting.

## 14. The GitHub Action

Packaged as a composite action that installs `ctm` with uv.

Modes:

| Mode | What it does | Risk |
|---|---|---|
| `advise` (default) | Full suite runs as before; the Action posts a comment ranking the tests that matter for this change and why | None |
| `order` | Full suite runs, but in ranked order with fail-fast reporting, so failures show up sooner | None; total time unchanged |
| `gate` | Only the selected tests run on the pull request; the full suite still runs after merge on the main branch | Possible misses, measured by shadow mode |

**Shadow mode.** In every mode, after the full suite runs (on the PR in `advise` and `order`, after merge in `gate`), the Action records whether the selected tests would have caught every failure. This gives a real-world miss rate on the user's own repo.

**Cold start.** With no history, the Action uses `coverage` (built from one full run) and `import-graph`. History accumulates in a dedicated branch (`ctm-data`) as small Parquet files, written only from the main branch, never from PR code. Writes use a concurrency group so two merges never race, and the branch is squashed to a single commit monthly so it does not grow forever.

**Pull requests from forks.** On a `pull_request` event from a fork, GitHub gives a read-only token, so the Action cannot comment there. The fork path is split in two:

1. The `pull_request` job (no secrets, read-only) computes the ranking and uploads it as a small JSON artifact.
2. A separate `workflow_run` job (has write access, never checks out PR code) downloads that artifact, treats it as untrusted data, validates it against a strict JSON schema with size limits, never executes or interpolates it into shell commands, and posts the comment.

This is the known safe pattern for the artifact handoff; the threat model in Phase 7 covers it.

**Overhead.** The Action's own cost (installing `ctm`, fetching the data branch, scoring) is measured on the demo repo and shown in the comment footer. If it costs more than it saves on a repo, the docs say so plainly: on very fast suites, `advise` is still useful; `gate` is not.

**Practical limits.** `order` mode detects pytest-xdist (which ignores ordering) and warns. Reordering can expose order-dependent tests; those are reported, not hidden. `gate` mode is documented as needing branch protection or a merge queue, with a written revert procedure if the post-merge full run fails.

**Safety rules.**

- Never uses `pull_request_target` with a checkout of PR code.
- Permissions: `contents: read`, `pull-requests: write` only; `contents: write` only for the `ctm-data` job on the main branch.
- LLM keys are optional secrets, unavailable to forks' PRs by GitHub's design; the Action falls back to templates.
- Pinned dependency versions; the Action's own release is tagged and its hash documented.

**Demo repo.** A small public repo with a few hundred tests and the Action installed, where anyone can read the bot's comments on real PRs.

## 15. Dashboard

A static site on GitHub Pages. GitHub Release downloads send no CORS headers, so the browser cannot read them directly. The explorer instead reads small per-commit Parquet files published alongside the site on Pages (or from Hugging Face if its CORS headers are confirmed in Phase 3), queried with DuckDB-WASM. The first screen uses small precomputed JSON so it loads fast. The site is pinned to one dataset version, shown on every page, so its numbers always match `docs/eval.md`.

Pages:

1. **Overview.** The Pareto chart per repo and pooled, with policy toggles and the confidence bands. One sentence answer at the top, generated from the data ("At 20% of test time, `learned` catches 91% of planted bugs on click, `coverage` 88%").
2. **Commit explorer.** Pick a repo and commit: the diff, the planted bugs, which tests caught each, and where each policy ranked those tests.
3. **Real failures.** The section 12 results with links to the original PRs.
4. **Dataset.** Schema, row counts, download links, manifest, license notes, how to rebuild.
5. **Methodology.** No look-ahead, mutant bias, flaky handling, threats to validity, in plain words.
6. **Use it.** The Action's install snippet and the demo repo link.

Requirements: works without JavaScript for the overview (static fallback image and table), keyboard navigable, readable in light and dark, under 300 KB before the DuckDB-WASM bundle, which loads only on the explorer.

## 16. Quality and proof

| Kind | What |
|---|---|
| Unit tests | Every module; target 90% line coverage on `ctm` |
| Property tests | Hypothesis: every mutant parses, changes exactly one node, keeps line count; changed-line parser agrees with `git diff --numstat` |
| Golden tests | A tiny fixture repo with known commits and known kills; the full pipeline must reproduce the exact tables |
| Leak test | Section 11; runs in CI |
| Reproducibility | Rebuilding a dataset shard gives identical rows except timing columns |
| Integration | The Action runs on the demo repo in CI on a scripted PR |
| Frontend | Vitest for data code, Playwright for page flows and accessibility (axe) |
| Static checks | ruff, pyright (strict on `ctm`), eslint, TypeScript strict |

Every phase ends with its checks green, its demo working, and its results written down.

## 17. Repository layout

```
ci-time-machine/
  src/ctm/
    cli.py            typer entry point
    history.py        commits, changed lines, import graph
    envs.py           python-by-date, install chain
    runner.py         pytest runs, junit parsing, timeouts
    mutate.py         AST operators
    label.py          baseline, mutants, kills
    coverage.py       per-test coverage contexts
    dataset.py        schema, Parquet writing, manifest
    policies/         one module per policy
    features.py       ranker features
    ranker.py         LightGBM walk-forward
    backtest.py       engine, metrics, bootstrap
    realfail.py       PR-head failures
    llm/              adapter, triage, explain
    action/           code used by the GitHub Action
  repos/              per-repo config (toml)
  tests/              unit, property, golden fixtures
  action.yml          the GitHub Action
  web/                dashboard (Vite, React, TS)
  .github/workflows/  ci, dataset-build, dataset-weekly, pages, release
  docs/
    plan/             this plan
    eval.md           results, updated each phase that measures something
    methodology.md
    dataset-card.md
```

## 18. Stack

| Part | Choice | Why |
|---|---|---|
| Language | Python 3.13 for `ctm` | Probe ran on it; LightGBM and pyarrow have wheels |
| Packaging | uv | Fast, manages old Pythons, `--exclude-newer` |
| CLI | typer | Small, typed |
| Data | pyarrow, DuckDB | Parquet in and out, SQL for analysis |
| ML | LightGBM, scikit-learn (metrics only) | Ranking objective, fast on CPU |
| Coverage | coverage.py with dynamic contexts | Per-test line coverage |
| LLM calls | httpx | No vendor SDKs; one adapter |
| Tests | pytest, hypothesis | |
| Lint and types | ruff, pyright | |
| Web | Vite, React, TypeScript, DuckDB-WASM, Observable Plot | Static, fast, SQL in the browser |
| Web tests | Vitest, Playwright, axe-core | |
| Hosting | GitHub Pages, GitHub Releases, Hugging Face datasets | Free, no card |
| Compute | GitHub Actions on public repos, the laptop for development | Free |

## 19. Cost

Rs 0. Standard GitHub-hosted runners are free for public repositories. Pages, Releases and Hugging Face datasets are free. LLM use is optional and fits free tiers; with no key, nothing breaks.

## 20. Risks

| Risk | Effect | Answer |
|---|---|---|
| Old commits stop installing | Less history | Section 6 chain; install rate reported; choose repos where it holds |
| Mutants favour coverage policies | Inflated scores for some policies | Stated bias; real-failure check (section 12) |
| Learned ranker does not beat baselines | Weaker headline | Report it; ship the best baseline; the dataset and engine still stand |
| Suites are short (20 s) | "Time saved" is near zero once overhead counts | Fixed overhead in the cost model; one candidate repo with a suite of several minutes screened in Phase 1, labelled with covering-tests-only mutant runs to keep cost down |
| Results look circular (mutants favour coverage) | Interviewers dismiss the headline | `coverage-oracle` ceiling, new-versus-modified split, difficulty bands, real-failure check; the write-up leads with the gaps |
| Learned model uses features users cannot have | Backtest winner cannot ship | Deployable and upper-bound feature sets kept apart (section 10) |
| Scheduled workflows paused after 60 days of no activity | Dataset stops growing | Weekly job also runnable by hand; a note in the README; the site pins a dataset version |
| Owner cannot explain code in interviews | Project backfires | Each phase ends with the owner walking through every new module unaided |
| Free runner limits change | Slower builds | Builds are sharded and resumable; laptop can build too |
| Upstream test suites use network | Flaky labels | Per-repo skip lists; network tests excluded and listed |
| Action misused with `pull_request_target` | Security hole for users | Docs and a startup check that refuses to run in that event with PR code |
| Scope grows | Unfinished project | Phases are cut so each one leaves something complete and shown |

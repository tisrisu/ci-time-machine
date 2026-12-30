# CI Time Machine: summary

The short version of the plan. The full plan is in [design.md](design.md) and [phases.md](phases.md).

## What it is

Every time a programmer changes code, a robot runs all the tests. On big projects that takes a long time, and teams guess at ways to run fewer tests without knowing what those guesses cost.

CI Time Machine answers the question with history. It takes real projects, goes back through their past changes, and plants small fake bugs in exactly the lines each change touched. It runs every test to see which ones catch each bug. Then it replays different "which tests first" strategies through that history, never letting a strategy peek at the future, and scores them: how much test time each one needs to catch how many bugs.

Three things come out of it:

- **An open dataset** of planted bugs and the tests that catch them, for four real Python projects, growing every week.
- **Results**: a chart of time saved against bugs caught for every strategy, including a machine-learning ranker, with honest confidence intervals and a check on real bugs.
- **A GitHub Action** anyone can add to their repo. On each pull request it says which tests matter for this change and why, and can run those first.

## Why it stands out

Commercial tools (Develocity, Launchable) can simulate their own selection on your history, but only theirs, and the data stays private. Free tools only skip tests by coverage. This project is open and reproducible: it compares many strategies on the same history, against a ceiling no real tool can reach, publishes the data so anyone can check, and ships the winner as a tool with a shadow mode that keeps measuring how often it would have missed.

The honest headline is not "catches 91%". Planted bugs sit in changed lines, so coverage-style strategies win partly by design. The findings that matter are the gaps: how far each real strategy is from the ceiling, and how much worse everything gets on brand-new lines that no past run has covered.

## Built with

| Part | Tools |
|---|---|
| Core | Python 3.13, uv, typer |
| Data | Parquet, DuckDB, published on GitHub Releases and Hugging Face |
| Machine learning | LightGBM ranker with walk-forward training |
| AI | Optional LLM: Groq, Gemini, OpenRouter or local Ollama, with templates when off |
| Infra | GitHub Actions for dataset builds, scheduled growth, the Action itself |
| Website | Vite, React, TypeScript, DuckDB-WASM, GitHub Pages |

Cost: zero. No credit card anywhere.

## Already proven

A one-day probe on `pallets/click` in December 2026: 50 of 50 recent commits installed, 243 labelled bugs from 362 planted, and a typical bug caught by only about 10 of 2,600 tests. Commits from 2020 needed an older Python, which the plan handles in Phase 1.

## Ground rules

- No look-ahead, enforced by a guard and a test for each way it could leak.
- The main metric is fixed before the machine-learning model is run; comparisons use paired block-bootstrap intervals.
- Each phase has a time box and a fixed cut order; the dataset, backtest, honest comparison and `advise` mode are never cut.
- You explain every new module unaided before each checkpoint.
- Planted bugs are not real bugs; the bias is stated and real failures are checked separately.
- The learned model ships only if it beats the best simple strategy; otherwise the simple one ships and the report says why.
- The Action never removes the full test run from the main branch, and never runs PR code with write permissions.
- No source code goes to an LLM unless the user turns that on.
- No AI-sounding text, and no tool names, anywhere in the repo.

## Phases

Each phase is built, checked, tested against its own list, then committed. The next starts only when the current one is done.

| # | Phase | What you get | Status |
|---|---|---|---|
| 0 | Setup | Repo, tooling, CI, probe code under tests | done |
| 1 | Environment time travel | Old commits install; repos chosen by numbers, incl. one long suite | done |
| 2 | Labelling engine and first result | Reproducible dataset for one repo, first chart in README | done |
| 3 | Dataset at scale | Dataset v1 published, growth job proven | done, with v2.0 |
| 4 | Policies and backtest | All strategies vs a ceiling, splits, leak guards, first eval | done |
| 5 | Learned ranker | Deployable ML ranker compared honestly with ablations | done, `coverage` stays |
| 6 | Write the missing test | A model writes tests for planted bugs that no test caught ([plan](phase-6.md)) | in progress |
| 7 | GitHub Action | Fork-safe comments on real PRs in a demo repo, threat model | not started |
| 8 | Dashboard | Public site with charts and commit explorer | not started |
| 9 | Real failures and hardening | Real bugs checked, security review | not started |
| 10 | Launch | README, video, releases, posts | not started |

## What you will be asked to do

| Phase | Your part |
|---|---|
| 0 | Create the GitHub repo, confirm the license |
| 3 | Make a free Hugging Face account and token |
| 6 | Make one free Groq key, start the workflow about once a day for up to five days, read the tests that worked (up to an hour) |
| 7 | Create the demo repo, open and merge a few PRs, open one PR from a second account's fork |
| 8 | Pick a visual direction from three mockups |
| 10 | Choose voice-over or captions, choose where to post, approve all public text |
| Every phase | Run the git commands given at the checkpoint, and say go for the next phase |

## Progress notes

Added at the end of each phase: what was built, what was left out, anything surprising.

**Phase 0 (2026-12-15).** Built the uv project, the `ctm` CLI, diff parsing and the mutation operators carried over from the probe, with 22 tests at 96% coverage, CI, and the trace scan. The first push failed because `astral-sh/setup-uv` has no `v10` major tag; actions are now pinned to commit SHAs. Nothing was left out.

**Phase 1 (2026-12-15).** Built repo configs, the test runner (JUnit, two-run baseline, flaky detection, overhead), Python-by-date and the three-step install chain pinned to each commit's date, and `ctm screen`. Eight candidates screened, 30 commits each over three years: click, marshmallow, more-itertools and networkx chosen (all 30/30 healthy), see [repos.md](../repos.md). The 2020 click commit from the probe now installs on its own (Python 3.8, deps-only). Surprises: marshmallow and rich needed test-only packages in their configs; one marshmallow test puts the clock time in its id, which looks flaky until Phase 3 normalises ids. Screening ran on Windows; numbers are measured again on Linux in Phase 3.

**Phase 2 (2026-12-18).** Built the labelling engine: mutation operators, new-or-modified line tags, test identity, per-test coverage, planting with hash-checked restore, a content-addressed cache, Parquet shards with a manifest, `ctm build`, and a thin backtest with the first chart in the README. click: 300 commits, 2,126 planted bugs, 1,215 caught. Running the tests that covered the changed lines first catches 68% of bugs in modified lines at 5% of test time, against 34% in suite order. Surprises: on click, pytest's fixed start-up is about two thirds of a run, so with it counted no ordering catches anything in the first half; the coverage JSON export reached 5 GB per commit and was replaced by reading the SQLite file; on Windows, killed launchers and orphaned test processes held pipes open for hours until `run_tree` killed the process tree and wrote to files. Left undone: the rebuild check covered 13 of 50 commits, and the timeout flip rate there was 7.4%, above the 2% target, all from commits built while the machine was loaded (see [phase-2.md](phase-2.md#record-of-checks)).

**Phase 3 (2026-12-22, reopened and finished 2026-12-23).** Built commit plans split into balanced shards, the build, release and weekly workflows, a merge that can add to an earlier release, `ctm validate`, and the dataset card. v1.0 held 1,200 commits of four projects and 7,499 planted bugs, 7,310 of them labelled, built in 1 hour 30 minutes on free runners. The weekly job then published v1.1 with 4 new commits and every old row unchanged. The repeat check that fell short in Phase 2 passes: 50 click commits built twice gave identical tables and no timeout flips. Surprises: one planted bug built an endless list and took its machine down, so test processes now have a 4 GB limit; printing tracebacks for a thousand failures looked like a hang; and a build that fits in one shard failed to merge, because the download action drops the folder of a single artifact. Left out: small per-commit files for the dashboard, since browsers can read parts of the normal tables from Hugging Face. Not explained: three of the four machines lost in the first full build (no cause found for click's, networkx's two not investigated); none were lost in the second (see [phase-3.md](phase-3.md#record-of-checks)). While preparing Phase 4, most networkx labels in v1.0 and v1.1 turned out to be wrong: pytest had run no test, and that was counted as "survived". [v2.0](../dataset.md) is rebuilt from scratch with the cause fixed: 7,480 planted bugs, 7,270 labelled, and networkx catches 80% instead of 25%. The lesson: a catch rate far from the other repos' is a reason to stop and look.

**Phase 4 (2026-12-23 to 2026-12-24).** Built a replay that hides everything a CI system would not have known, seven ways to order tests plus an oracle, metrics on test time and on full time, bootstrap intervals, `ctm backtest`, and [eval.md](../eval.md). Running first the tests that ran the changed lines finds 96.5% of a commit's bugs in the first 20% of test time, against 49.1% for the usual order and 97.3% for the oracle. On two of the four projects, running the fastest tests first does as well. Surprises: on short suites pytest's start-up is most of the run, so ordering saves almost nothing there; and pytest-testmon catches bugs that `coverage` misses, because it looks at whole functions and not at lines. The lessons: an interval that misses its own score, or has no width, is a bug in the method; and a tool that seems to choose everything, or nothing, is more likely set up wrong than bad.

**Phase 5 (2026-12-24 to 2026-12-27).** Built a learned ranker (LightGBM, trained on the other three projects), the simple rule `affected`, an order that knows the answers, and one scoring run on the last 70% of the commits with settings committed beforehand. Neither candidate is clearly better than `coverage`: the ranker is 0.47 points ahead (-0.78 to 1.76), `affected` 0.67 (-0.02 to 1.56). So `coverage` stays the default, see [eval.md](../eval.md#does-a-learned-ranker-do-better). Left out: the history of real CI failures, which the dataset does not have. Surprises: a rule of a few lines does as well as the model, and training on a project's own past does worse than training on other projects. The lesson: measure the room above the baseline before building something to fill it.

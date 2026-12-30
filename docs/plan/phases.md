# CI Time Machine: phases

What each phase must achieve, how it is checked, and where it is committed. The design is in [design.md](design.md).

## How the work runs

- **One phase at a time.** The next phase starts only when the current one is finished and the owner says go.
- **Planning each phase.** At the start of a phase, a detailed plan goes in `docs/plan/phase-N.md`: small tasks, each with exact files, commands and tests. This file says what a phase must achieve; the phase plan says how.
- **Every phase runs the same four steps:**
  1. **Build.** Small tasks, each with its tests written alongside, committed at natural points.
  2. **Check.** Lint (ruff, eslint), types (pyright, tsc), and the full test suite all green locally and in CI.
  3. **Test against the phase's "done when" list.** Each item is run and its output recorded in the phase plan, not assumed. The phase demo is run end to end.
  4. **Commit.** Update the status table and progress notes in [summary.md](summary.md), list anything left undone, then the phase checkpoint is committed and merged.
- **Git.** The owner runs all git commands; at each checkpoint the exact commands are given. Convention:
  - one GitHub issue per phase, opened at the start;
  - one branch per phase, `phase-N-<topic>`;
  - small commits with plain messages saying what changed;
  - a pull request into `main` at the end, closing the issue, merged by the owner once CI is green.
- **No traces of tooling.** Before every checkpoint, a scan of tracked files for assistant or tool names must come back empty.
- **Changing the plan.** If a phase shows the design is wrong, work stops, the reason is written down, design.md is updated, then work carries on.
- **Owner walkthrough.** Before each checkpoint the owner explains every new module unaided: what it does, why it is built that way, and what would break it. Anything the owner cannot explain is simplified or documented until they can. This is how the project stays theirs in an interview.
- **Time boxes and cut order.** Each phase has a time box (table below). If a phase runs past 1.5 times its box, work stops and the cut list is applied, in this order, before anything core is touched:
  1. `gate` mode (keep `advise` and `order`);
  2. LLM explanations (keep templates; keep log triage only if it beat the baseline);
  3. the weekly growth job (keep manual runs);
  4. the third source repo (keep two);
  5. dashboard commit explorer (keep the overview).
  The dataset, the backtest with its leak guards, the honest comparison and `advise` mode are never cut.
- **Nothing is cut silently.** If something in a phase cannot be done, it is listed in the progress notes with the reason.

## Overview

| Phase | Name | What exists at the end | Time box |
|---|---|---|---|
| 0 | Setup | Repo, tooling, CI, probe code ported with tests | 2 days |
| 1 | Environment time travel | Old commits install reliably; repos chosen with measured install rates, including one long-suite repo | 1 week |
| 2 | Labelling engine and first result | Reproducible dataset for one repo, plus a thin first backtest (three policies) and one chart in the README | 1.5 weeks |
| 3 | Dataset at scale | Sharded builds on GitHub Actions; dataset v1 published; growth job proven | 1 week |
| 4 | Policies and backtest | All baseline policies, oracle ceiling, splits, paired block bootstrap, leak guards, `docs/eval.md` v1 | 1.5 weeks |
| 5 | Learned ranker | Deployable and upper-bound rankers with ablations; `docs/eval.md` v2 | 1 week |
| 6 | Write the missing test | A model writes tests for planted bugs that no test caught; a program and the owner judge them | 1 week |
| 7 | GitHub Action | `advise`, `order`, `gate`, shadow mode, fork-safe comments, threat model, demo repo | 2 weeks |
| 8 | Dashboard | Static site with Pareto charts, commit explorer, dataset and methodology pages | 1.5 weeks |
| 9 | Real failures and hardening | Real PR failures replayed; security review against the threat model; failure drills | 1 week |
| 10 | Launch | README, demo video, final eval, releases, posts | 4 days |

Phases 1 to 5 are the core: they produce the dataset and the results. A first visible result (a real chart in the README) exists at the end of Phase 2, not at the end. Phases 6 to 8 turn the results into a product people can use and see. Phases 9 and 10 make it trustworthy and public. Time boxes are estimates for steady part-time work.

---

## Phase 0: Setup

**Goal.** A repository that builds, tests and lints on every push, with the probe's working code brought in under tests.

**Owner does:**

- Create the public GitHub repo and say the name (suggested: `ci-time-machine`).
- Confirm the license (Apache-2.0 suggested, same as the earlier project).

**Builds:**

1. Layout from design section 17, with empty modules where needed.
2. uv project, Python 3.13; ruff and pyright settings; pytest and hypothesis.
3. `ctm` CLI with `--version`.
4. Port from the probe: changed-line parsing and the six mutation operators, now in `history.py` and `mutate.py`, with the probe's self-test turned into pytest tests.
5. CI workflow: ruff, pyright, pytest with coverage report, on push and PR.
6. `LICENSE`, `.gitignore`, `.editorconfig`, README stub (one paragraph plus "work in progress").
7. The tooling-trace scan as a small script, run in CI.

**Tests:** ported mutator tests; a property test that every generated mutant parses and changes one node; changed-line parser tested on a fixture diff.

**Done when:**

- `uv run pytest`, `uv run ruff check`, `uv run pyright` pass locally.
- CI is green on the first push.
- `uv run ctm --version` prints the version.

**Demo.** CI badge green; `uv run pytest -q` output.

**Commit checkpoint.** Commands for `git init`, first commit with the plan docs, adding the remote, pushing `main`, opening the Phase 1 issue.

---

## Phase 1: Environment time travel

**Goal.** Given any commit of a Python repo, get a working test environment, or a recorded reason why not. Then choose the three source repos with numbers, not guesses.

**Builds:**

1. `envs.py`:
   - CPython release-date table and the "newest Python allowed at this date" rule, reading `requires-python`, classifiers and `tox.ini`;
   - `uv python install` per version, cached;
   - the install chain from design section 6 (editable, then deps plus source path, then requirement files);
   - `--exclude-newer <commit date>` on every install;
   - an install record per attempt.
2. Per-repo config format (`repos/<name>.toml`) with validation.
3. `runner.py`: run the configured test command with JUnit output and a timeout; parse outcomes and per-test durations; run twice for the baseline and mark flaky tests.
4. `ctm screen <repo> --sample 30 --since 2021`: picks commits spread evenly across the period and reports install rate, suite time, flaky count, and test count over time.
5. Screening of six candidates: five fast library suites (`pallets/click`, `pallets/jinja`, `marshmallow-code/marshmallow`, `more-itertools/more-itertools`, `Textualize/rich`) and at least one project whose suite takes several minutes (shortlist drawn up at the start of the phase, for example a larger pure-Python project with a pytest suite and no network needs). If any proves unusable (network-heavy, install failures), it is replaced and the reason noted. Repos are chosen on install rate and suite health only, before any policy has been run on them.
6. Per-repo overhead measurement: full wall time minus the sum of test durations, used later by the cost model.

**Tests:** Python-by-date rule on a table of known cases; install chain with a fake build that fails editable mode (falls through to strategy 2); JUnit parser on fixture files including errors, skips and xfails; flaky detection on fixture pairs; config validation errors.

**Done when:**

- The chosen repos (three fast, one long-suite) each install and run their suite on at least 85% of 30 commits sampled across their last three years, including the earliest year. "Run" means at least 95% of collected tests pass on the clean commit and the test count is no more than 20% below the previous sample that ran (suites grow, so only a drop counts); a suite that errors at collection does not count.
- The 2020 click commit that failed in the probe now installs automatically, with no manual steps.
- `docs/repos.md` records all five candidates with their screening numbers and why each was chosen or dropped.

**Demo.** `ctm screen` output for the three chosen repos.

**Commit checkpoint.** Branch `phase-1-envs`; PR closes the Phase 1 issue.

---

## Phase 2: Labelling engine and first result

**Goal.** For one repo and a range of commits, produce the full labelled dataset exactly as design section 8 describes, prove it is reproducible, and put a first real result in the README.

**Builds:**

1. Remaining mutation operators (return value, statement removal, argument drop), duplicate removal, and the new-or-modified line tag.
2. Test identity rules from design section 7, including renames and moves.
3. Determinism settings: pinned `PYTHONHASHSEED`, timeout as a multiple of the baseline time.
4. `label.py`: baseline twice, plant each mutant, run the suite, record catches, status and seconds; restore the file every time, verified by hash. For the long-suite repo, a mutant runs only the tests that cover its line (the full suite still runs for baselines).
5. `coverage.py`: one coverage run per commit with per-test contexts; stored as per-test line ranges.
6. `dataset.py`: Parquet schema v1, writing per-commit shards, merging, `manifest.json` with hashes and counts.
7. Resumable, content-addressed cache: a finished (repo, commit, mutant) is never rerun.
8. Local parallelism with isolated worktrees and environments per worker.
9. `ctm build <repo> --commits N --workers W`.
10. **Thin first result:** a minimal backtest with three policies (`all`, `random`, `coverage` with line remapping) and one Pareto chart, added to the README. Phase 4 replaces it with the full engine.

**Tests:** property tests for all operators (parse, one node changed, line count kept); test-identity rules on fixture renames; golden test on a small fixture repo created in the test suite, with known commits and known kills, where the whole pipeline must reproduce exact tables; file restore verified after a forced crash mid-mutant; cache resume after a killed run gives the same final tables; line remapping through a diff on fixture cases.

**Done when:**

- `ctm build click --commits 300` finishes and writes a dataset with manifest.
- Running 50 of those commits a second time from scratch gives identical tables except timing columns, ignoring mutants marked `timeout` in either run; the timeout flip rate is recorded as a metric and is under 2%.
- Coverage table size for 100 commits is under 50 MB.
- No mutant ever left behind in a source file (check runs after the build).
- The README shows the first chart, built from this dataset.

**Demo.** DuckDB query over the dataset (mutants by operator and line kind, catch counts by difficulty band), then the README chart.

**Commit checkpoint.** Branch `phase-2-labels`.

---

## Phase 3: Dataset at scale

**Goal.** Build the dataset for all chosen repos on free GitHub runners, publish v1, and make it grow on its own.

**Owner does:** create a free Hugging Face account and a write token (stored as a repo secret).

**Builds:**

1. `dataset-build` workflow: a matrix that shards commit ranges across jobs (each well under the 6-hour job limit), uploads shard artifacts with 1-day retention to stay inside artifact storage limits, and a merge job that validates and assembles the dataset.
2. Retry and resume: a failed shard can be rerun alone.
3. `ctm validate`: schema checks, referential checks (every kill points to a real mutant and test), count checks against the manifest.
4. Release workflow: on a tag, attach the dataset to a GitHub Release and push it to Hugging Face with `docs/dataset-card.md`.
5. `dataset-weekly` workflow: adds the newest commits of each repo and publishes a minor version. Runs on a schedule and by hand (`workflow_dispatch`).
6. Dataset statistics script, output in `docs/dataset.md`.
7. Per-commit small Parquet files for the dashboard explorer, and a check of whether Hugging Face file URLs send CORS headers (decides where the dashboard reads from).

**Tests:** shard split and merge give the same result as one local build on a small range; validator catches each kind of broken input; manifest hashes verified after download.

**Done when:**

- Dataset v1.0 is published: all chosen repos, at least 300 commits each where history allows, at least 3,000 labelled mutants in total.
- Downloading v1.0 from both places and running `ctm validate` passes.
- The growth workflow, triggered by hand, produces v1.1 with only new commits added (a scheduled run is not waited for).
- The CORS check result is recorded and the dashboard data location decided.
- Build time and runner minutes are recorded in `docs/dataset.md`.

**Demo.** The release page, the Hugging Face page, and `docs/dataset.md` numbers.

**Commit checkpoint.** Branch `phase-3-scale`; tag `dataset-v1.0` given as a command.

---

## Phase 4: Policies and backtest

**Goal.** Score every baseline policy fairly, with confidence intervals, and prove there is no look-ahead.

**Builds:**

1. Policy interface, all baseline policies from design section 9, and the `coverage-oracle` ceiling.
2. Import-graph builder per commit (static, from AST imports).
3. `backtest.py`: walk-forward engine in first-parent order, time accounting with per-repo overhead, metrics from design section 11, splits by repo, line kind and difficulty band.
4. Statistics: paired moving-block bootstrap on per-commit differences.
5. Leak guards from design section 11 that apply to baselines, each with its test, running in CI.
6. testmon check: on 15 commits per repo, run real pytest-testmon (a version that supports that commit's Python) and report the Jaccard overlap with the `coverage` policy.
7. `ctm backtest --dataset v1.0` writing results tables and Pareto chart images.
8. `docs/eval.md` v1: tables, charts, method, threats to validity, and the pre-registered primary metric and budget for Phase 5.

**Tests:** each policy on a fixture with an obvious right answer; metric functions against hand-computed values; time accounting against a fixture with known overhead; bootstrap stability with a fixed seed; each leak guard tested by injecting that exact leak and checking it fails.

**Done when:**

- Results for all baselines, with the oracle ceiling, pooled and split by repo, line kind and difficulty, with 95% intervals.
- Every leak guard green in CI, and each shown to fail on its planted leak.
- testmon overlap reported.
- The primary metric and budget for Phase 5 are written in `docs/eval.md` and committed before Phase 5 starts.
- `docs/eval.md` v1 in plain words, leading with the gap to the oracle and the new-versus-modified gap, and saying where each policy fails.

**Demo.** The Pareto chart with the oracle line, and the new-versus-modified split.

**Commit checkpoint.** Branch `phase-4-backtest`.

---

## Phase 5: Learned ranker

**Goal.** Find out, honestly, whether a learned ranker beats the best baseline.

**Builds:**

1. `features.py`: the deployable and upper-bound feature sets from design section 10, each computed from information available at the commit only.
2. `ranker.py`: LightGBM LambdaRank, walk-forward training every 20 commits, hyperparameters tuned on the first 30% of commits then frozen, fixed seeds.
3. Cross-repo evaluation: train on two repos, test on the third, for all three rotations.
4. Ablations: one feature group removed at a time.
5. Feature-leak test: every feature for commit k is recomputed from a dataset truncated at commit k, and must match.
6. `docs/eval.md` v2.

**Tests:** feature functions on fixtures; leak test; training reproducible with fixed seed; model files small and loadable by the Action code.

**Done when:**

- Within-repo and cross-repo results for both feature sets, on the held-out 70% of commits, next to the best baseline and the oracle.
- Ablation table.
- A written decision using the pre-registered metric: the Action's default policy is the deployable `learned` model only if the paired block-bootstrap 95% interval of its difference from the best baseline excludes zero in its favour; otherwise the best baseline. Either outcome is fine; the decision and the numbers go in `docs/eval.md`.

**Demo.** Pareto chart with `learned` added; ablation table.

**Commit checkpoint.** Branch `phase-5-ranker`.

---

## Phase 6: LLM layer

> Replaced on 2026-12-29 by [phase-6.md](phase-6.md): a model writes the missing test. Measuring showed that log triage and explanations need no LLM. The first plan stays below for the record.

**Goal.** LLM help where it earns its place, measured, and never required.

**Owner does:** make free API keys for Groq and Gemini (and optionally OpenRouter); install Ollama with one small model; label 100 CI logs blind (about 90 minutes, with a simple labelling page provided).

**Builds:**

1. `llm/adapter.py`: provider chain, disk cache, budget, timeouts, fall-through on errors, a no-LLM mode.
2. First, count the failed job logs still available (GitHub keeps them up to 90 days) and set the eval target to that count, adding other active pytest projects if needed.
3. CI-log collection: up to 300 failed job logs from the chosen repos' public Actions history, trimmed to the failing step's tail, stored in `ci_logs`.
4. A local labelling page (static HTML) so the owner can label 100 logs without seeing model output.
5. `llm/triage.py`: classifier prompt with few-shot examples taken from outside the eval set; keyword-rule baseline.
6. `llm/explain.py`: reasons to plain sentences, with the grounding check from design section 13 and template fallback.
7. Eval in `docs/eval.md`: triage accuracy and per-class precision and recall for each provider and the baseline; explanation grounding pass rate.

**Tests:** adapter fall-through with fake providers (timeout, 429, bad JSON); cache hits; grounding check rejects invented files, tests and numbers; the full pipeline with LLM off.

**Done when:**

- Triage beats the keyword baseline on the 100 hand-labelled logs, or the report says it does not and the Action uses the baseline.
- Explanations pass the grounding check at least 95% of the time on 200 generated comments; every failure falls back to the template.
- Every command still works with no keys set.

**Demo.** Side-by-side: template comment versus LLM comment for three real commits; the triage results table.

**Commit checkpoint.** Branch `phase-6-llm`. Keys never committed; the trace scan also checks for key-shaped strings.

---

## Phase 7: GitHub Action

**Goal.** Anyone can add one block to a workflow and get useful, safe test ranking on their pull requests.

**Owner does:** create a public demo repo (a small Python project with a few hundred tests, or an approved fork), open and merge a few scripted PRs when asked, and open one PR from a second GitHub account's fork (a friend's account works).

**Builds:**

1. `action.yml` composite action installing `ctm` with uv, pinned.
2. Modes `advise`, `order`, `gate` from design section 14.
3. Cold start from one full run; history kept in the `ctm-data` branch, written only by the main-branch job, under a concurrency group, squashed monthly.
4. Shadow mode: after the full run, record whether the selection would have caught every failure; keep a running miss rate.
5. PR comment: top tests, reasons, miss-rate line, the Action's own overhead, collapsed details; edited in place on new pushes, never spammed.
6. Fork path: `pull_request` job uploads ranking JSON; `workflow_run` job validates it against a strict schema with size limits and posts the comment, never checking out or executing PR content.
7. A startup check that refuses to run on `pull_request_target` with PR code checked out; xdist detection with a warning in `order` mode.
8. `docs/security.md` threat model, written in this phase: token scopes per job, fork path, artifact handoff, data branch writes, LLM data flow, the Action's own dependency supply chain.
9. Usage docs with copy-paste workflow files for each mode, including the `gate` requirement for branch protection or a merge queue and the revert procedure.
10. Demo repo wired up.

**Tests:** action logic unit-tested with recorded GitHub event payloads; schema validation rejects oversized, malformed and injection-shaped artifacts; an integration workflow in this repo that runs the Action against a fixture repo on every push; on the demo repo, three same-repo PRs (one that breaks a test, one that changes docs only, one large refactor) and one PR from a separate account's fork, with their comments checked.

**Done when:**

- The three same-repo PRs show correct comments; the breaking PR's failing test is in the top 10.
- The cross-fork PR gets its comment through the `workflow_run` path, with no secrets exposed to fork code.
- `gate` mode on the demo repo runs the selected subset on PRs and the full suite after merge, and shadow mode records the result.
- The Action's overhead on the demo repo is measured and shown.
- Permissions in every workflow file are the minimum listed in design section 14, and every threat in `docs/security.md` has a test or a written reason.

**Demo.** The demo repo's PR with the bot comment, opened live.

**Commit checkpoint.** Branch `phase-7-action`; tag `action-v1.0` given as a command.

---

## Phase 8: Dashboard

**Goal.** A public site where anyone can see the results in ten seconds and dig as deep as they like.

**Owner does:** pick one of three quick visual directions shown as static mockups.

**Builds:**

1. `web/` Vite, React, TypeScript strict.
2. Precomputed JSON for the overview; DuckDB-WASM loading the Parquet release for the explorer, only when opened.
3. Pages from design section 15: overview, commit explorer, real failures (filled in Phase 9), dataset, methodology, use it.
4. Static fallback for the overview without JavaScript.
5. Pages deploy workflow.

**Tests:** Vitest for data loading and number formatting; Playwright flows (overview loads, toggle a policy, open a commit, download link works); axe accessibility check with zero serious issues; Lighthouse performance score recorded.

**Done when:**

- The site is live on GitHub Pages, pinned to one dataset version shown on every page, and every number on it matches `docs/eval.md` for that version (checked by a script).
- Overview first load under 300 KB transferred, explorer loads the dataset and answers a query.
- Playwright and axe green in CI.
- Works on a phone width and in dark mode.

**Demo.** The live site: overview, then one commit in the explorer.

**Commit checkpoint.** Branch `phase-8-web`.

---

## Phase 9: Real failures and hardening

**Goal.** Check that conclusions hold on real bugs, and make the Action safe enough to recommend.

**Builds:**

1. `realfail.py`: list failed PR CI runs, fetch `refs/pull/<n>/head`, rebuild the environment at that date, reproduce, keep deterministic test failures; replay policies; report per repo.
2. Real-failures page filled on the dashboard; `docs/eval.md` v3.
3. Security review of the whole project against the Phase 7 threat model in `docs/security.md`, updated for anything added since.
4. Fixes for anything the review finds; dependency pinning and update policy.
5. Failure drills: provider outage (LLM off), runner timeout mid-build (resume), corrupted data branch (rebuild), each run once and recorded.

**Tests:** realfail pipeline on a recorded fixture of PR runs; every threat in the model mapped to a test or a written reason why not.

**Done when:**

- Real-failure results reported with their counts, including if the count is small.
- `docs/security.md` complete, with every item fixed or accepted with a reason.
- All three drills pass and are written up.

**Demo.** The real-failures table next to the planted-bug results.

**Commit checkpoint.** Branch `phase-9-harden`.

---

## Phase 10: Launch

**Goal.** Someone who has never heard of the project understands it in a minute and can use it in five.

**Owner does:** decide on the demo video voice-over (own voice or captions only) and where to post (Show HN, Reddit r/Python, X, LinkedIn).

**Builds:**

1. README: what it is, the headline chart, one-line results, install snippet, links to the site, dataset and eval.
2. A two-minute demo video (screen recording with captions).
3. Final `docs/eval.md` and `docs/methodology.md`, read through for plain language.
4. Releases: `ctm` on PyPI (free), `action-v1.x`, dataset version, all cross-linked.
5. Post drafts for each place, written in the owner's voice, for the owner to edit and post.

**Tests:** a fresh clone on a clean machine follows the README to a working local backtest; every link in README and site checked; trace scan over the whole history.

**Done when:**

- A fresh clone reproduces one repo's backtest numbers from the README alone.
- All releases published and linked.
- The owner has read and approved every public text.

**Demo.** The README and the video.

**Commit checkpoint.** Branch `phase-10-launch`; final tags given as commands.

---

## After v1 (only if wanted)

- More languages: JavaScript with Jest, Java with JUnit.
- Real-failure-weighted training once enough real failures exist.
- Flaky-test scoring as its own published result.
- A small paper-style write-up of the dataset.

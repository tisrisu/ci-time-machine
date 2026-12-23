# Phase 3: Dataset at scale

Goal and "done when" list are in [phases.md](phases.md#phase-3-dataset-at-scale). This file is the task list and the record of checks.

## Measured before planning (2026-12-18)

- **Runners.** On a public repository, standard Linux runners are free and unlimited: 4 CPUs, 16 GB RAM, 14 GB disk. On a private one they have 2 CPUs and 8 GB, and the free allowance is $12 a month at $0.006 a minute, about 33 hours. Either way a job ends at 6 hours, a matrix holds at most 256 jobs, and 20 jobs run at once ([limits](https://docs.github.com/en/actions/reference/limits), [runners](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)).
- **Work per repo.** Mutants planned on an even sample of the latest 300 commits, scaled up. A few commits hold most of the mutants, so these are rough: the same method gives 1,462 for click, and the real build has 2,126.

| Repo | Commits sampled | Estimated mutants in 300 commits | Most in one commit | Suite s |
|---|---|---|---|---|
| click | 40 | 1,500 (actual 2,126) | 200 (cap) | 10 |
| more-itertools | 16 | 1,700 | 44 | 14 |
| marshmallow | 18 | 500 | 13 | 4 |
| networkx | 21 | 6,600 | 200 (cap) | 177 |

- **Hugging Face and browsers.** A cross-origin range request for a public dataset file returned `206` with `access-control-allow-origin: *`. The dashboard can read Parquet straight from Hugging Face. Checked again on our own files after publishing.

## Decisions

- **The repository is public before the full build.** networkx alone needs more runner time than the private allowance.
- **Everything is built on Linux.** click is rebuilt too, so v1.0 does not mix platforms. The laptop build stays local as a comparison.
- **Commit list fixed once.** A first job resolves each repo's branch to one commit and writes the list; every shard job reads that list, so a push to a source repo during the build changes nothing.
- **`position` becomes the index in the repo's full first-parent history.** Today it is the index within one build, which would change between shards and every week. The repeat-build check then compares it again.
- **Shards balanced by estimated work**, not by commit count: planned mutants plus three clean runs, times the repo's suite time.
- **Mutant cap.** 200 for every repo. networkx was first planned at 50, on the fear of 200 mutants at 177 s each; in the pilot they took 6 s on average, because only covering test files run. If a commit ever passes the job limit, a rerun continues from its finished mutants. The cap stays a per-repo setting and goes into the manifest.
- **No tracebacks in test runs.** 25 of the pilot's 226 click mutants hit the 30 s limit on a suite that takes 7 s. Most were not hangs: they broke over a thousand tests each, and pytest spent the time formatting the failures. One that was still running after 100 s finishes in 19 s with `--tb=no`. Without this the dataset loses the bugs that are easiest to catch, and borderline runs flip between builds. The minimum timeout also goes from 30 to 60 s. Both change labels, so the label version is now 2.
- **4 GB of memory per test process.** The first full build lost 4 of its 60 machines. On one of them a mutant had turned `repeat(None, n)` into `repeat(None)`, and a test then built an endless list. With `prlimit --data` only that test fails. Limiting address space instead does not work: networkx's threads reserve over 4 GB while using about 0.5. No such mutant was found for the lost click machine, and the two networkx ones were not investigated, so machines may still be lost; `gh run rerun <run id> --failed` rebuilds only those shards.
- **Parquet with zstd.** The pilot's coverage table shrinks from 19.7 to 5.9 MB.
- **Resume.** Each job stops at 5.5 hours and always uploads its finished commits and its mutant cache. "Re-run failed jobs" downloads them and carries on. Shard artifacts are kept for 1 day as planned, so a rerun has to happen within that day.
- **Secrets stay away from old code.** Build jobs install and run years of third-party code, so they get a read-only token and no secrets. Only the publish job sees `HF_TOKEN`, and it runs none of that code. A build job is treated as able to write any artifact of its run: the plan is checked by hash, the merge reads each commit only from the job it was planned for and refuses rows of any other commit, and no workflow uses a shared cache. A build job could still falsify results of the new commits in its run, its own or, by replacing another job's artifact, those of another shard. That is not prevented, only noticed by a repeat build. Rows already published cannot change.
- **Versions.** The release workflow is started by hand with a build's run id and a version, and creates the tag itself. The first plan was to push a tag and publish the newest successful build, but that could have published a pilot. The weekly job takes the latest release, builds only commits after its last one, validates, and publishes the next minor version. Old rows are copied unchanged.
- **No per-commit files.** They were planned for the dashboard. Hugging Face answers range requests from browsers, so DuckDB-WASM can read just the parts it needs from the normal tables. Phase 8 adds small files only if that turns out too slow.
- **New dependencies.** `huggingface_hub`, in a `publish` group only. `duckdb` moves from the dev group to the package, because `ctm validate` checks the tables with SQL.
- **Two pull requests.** GitHub only offers a hand-started workflow once its file is on `main`, so tasks 1 to 5 are merged first and the pilot runs from `main`.

## Tasks

| # | Task | Files | Check |
|---|---|---|---|
| 1 | Stable `position`, per-repo mutant cap, build from a fixed commit list | `src/ctm/build.py`, `label.py`, `config.py`, `cli.py` | golden test; cap test |
| 2 | `ctm plan-shards`: commit list and balanced shards as JSON | `src/ctm/shards.py` | every commit in exactly one shard; balance on fixture weights |
| 3 | `ctm merge`: shards from many jobs and repos into one dataset | `src/ctm/dataset.py` | sharded build equals one local build on the fixture repo |
| 4 | `ctm validate`: schema, references, counts, hashes, no missing commit | `src/ctm/validate.py` | one broken input per rule, each caught |
| 5 | `dataset-build` workflow: plan, matrix, merge, validate | `.github/workflows/dataset-build.yml` | pilot run |
| 6 | Pilot: 10 commits per repo on runners | | all install; time, memory, and coverage size per repo measured |
| 7 | Repeat check: 50 click commits built twice on runners | | identical tables; timeout flip rate under 2% (missed in Phase 2) |
| 8 | Full build: 4 repos, 300 commits each | | `ctm validate` passes; at least 3,000 labelled mutants |
| 9 | Statistics, dataset card with source licences | `scripts/dataset_stats.py`, `docs/dataset.md`, `docs/dataset-card.md` | numbers match the manifest |
| 10 | Release by hand, to GitHub and Hugging Face | `.github/workflows/dataset-release.yml`, `scripts/publish_dataset.py` | download from both, `ctm validate` passes |
| 11 | Weekly growth, also by hand | `.github/workflows/dataset-weekly.yml` | v1.1 holds v1.0 unchanged plus new commits only |

Tasks 6, 7, 8, 10 and 11 run on GitHub and start only when the owner says so. The full build waits for the pilot.

## Risks the pilot settles

- **networkx run time.** Mutants run only covering test files, but how long that takes is not measured yet. If the pilot shows the full build above a day of wall time, networkx gets fewer commits or a lower cap.
- **networkx coverage size.** It has about five times click's tests. If it passes 50 MB per 100 commits, or the merge passes the runner's 16 GB, coverage is published as one file per repo.
- **Timeouts.** Parallel workers slow each other down, which caused the flips in Phase 2. If the rate stays above 2%, jobs use fewer workers.

## Wrong labels in 1.0 and 1.1

Found on 2026-12-22, while preparing Phase 4.

- **What was wrong.** In the 211 networkx commits before position 5914, 1,899 of 1,980 mutants were marked `survived` with no test run. For 1,789 of them the coverage table shows a test that runs the line. In those commits and in all of more-itertools, test ids start with the build folder, such as `.work.networkx.b1.tree.`, and that folder changes from commit to commit.
- **Why.** pytest looks for its settings in the folders above a project that has none. The work trees lie inside this repository, so it found our `pyproject.toml` and took this repository as the root. networkx got its own settings at position 5914, and from there on everything is right. networkx is also the only repo that picks test files from coverage, and the picked paths did not exist. pytest then writes an empty report, which was read as "no test failed".
- **Why nobody noticed.** `ctm validate` checked that the tables agree with each other, and they did. The pilot's and the full build's 24% catch rate on networkx, against 69 to 82% elsewhere, was a sign that was not followed up. The repeat check used click only.
- **Not affected.** click and marshmallow have settings of their own. more-itertools runs its whole suite for every mutant, so its labels are right; only its ids are wrong. The chart in the README uses click only.
- **Fix.** Work trees get an empty `pytest.ini` in the folder above them, and pytest gets the project as `--rootdir`. A run without any test is now `no-report`, never `survived`. `ctm validate` has two new rules, for build folders in test ids and for untested mutants on covered lines; it rejects 1.0 and 1.1. The label version is now 3, so the weekly job refuses to add to the old releases.
- **Checked.** One affected commit of each repo was built again on the laptop. networkx `68206456b`: 6 of 6 mutants went from `survived` with no test run to `caught`. more-itertools `73b4b905e`: clean ids, all 3 labels as before.

## The rebuild for 2.0

The first full build with the fix, run `51141028561` on 2026-12-22, finished 59 of 60 shard jobs.

- **The lost job.** In networkx commit `33d7236db9`, pytest died while it wrote its report and left only the XML header. Our code could not read it, and the error stopped the job. The mutant is `if w in lowlink`: running the job again stopped at the same place. It most likely repeats a loop without end until the memory limit is reached. A report that is cut off now counts as `no-report` for that one mutant.
- **The 59 finished jobs.** The validator's rules hold on them, apart from the four commits the lost job left out. networkx catches 79.5% of its labelled mutants, against 25% in 1.1, and commits before and after position 5914 now agree (79.6% and 79.2%).
- **An unreliable click test.** 23 of click's 2,126 mutants changed between `caught` and `survived` since 1.1. All 23 come from `test_echo_via_pager`, which also accounts for every flaky row in click's clean runs. 54 click mutants are caught by this test alone, most of them in the pager code it tests. Older releases have the same noise.
- **The second build.** Run `51239295791` has the fix for cut-off reports. All 60 jobs passed, and `if w in lowlink` is recorded as `no-report`.

## Record of checks

Filled in as each check is done. Last updated 2026-12-23.

| Check | Result |
|---|---|
| Sharded build equals one local build | Done on a small test repo with faked suite runs: same file hashes |
| Validator catches broken input | Done: one test per rule; the Phase 2 click dataset also passes every cross-table rule |
| Real run of plan, build, merge and validate | Done on two marshmallow commits |
| Pilot ([run](https://github.com/tisrisu/ci-time-machine/actions/runs/50368657369)): 10 commits of each repo | Done in 37 minutes: 40 of 40 commits installed with clean baselines, 321 mutants, 293 labelled, `ctm validate` passes on the runner and after download. networkx needs about 6 minutes of job time per commit |
| Coverage size | 48.4 MB per 100 commits in the pilot, 14.8 after zstd. One file for all repos is enough |
| Repeat check: 50 click commits built twice ([a](https://github.com/tisrisu/ci-time-machine/actions/runs/50378490845), [b](https://github.com/tisrisu/ci-time-machine/actions/runs/50378476963)) | Done: all five tables identical, 0 of 814 mutants flipped between timeout and a result |
| First full build ([run](https://github.com/tisrisu/ci-time-machine/actions/runs/50450454313)): 1,200 commits, 7,499 mutants | Failed after 2 hours: 56 of 60 jobs passed, 4 machines were lost |
| Second full build ([run](https://github.com/tisrisu/ci-time-machine/actions/runs/50582931946)), with the memory limit | Done in 1 hour 30 minutes: all 60 jobs and the merge passed on the first attempt, no machine lost. 1,200 of 1,200 commits healthy, 7,499 mutants, 7,310 labelled, 81 timeouts (1.1%). `ctm validate` passes on the runner and after download. 1,991 runner minutes, 1,591 of them networkx |
| Coverage size, full build | 150 MB for 1,200 commits, 12.5 MB per 100 commits. One file is still enough |
| Release v1.0 ([run](https://github.com/tisrisu/ci-time-machine/actions/runs/50598276561)) | Done in 46 seconds: published to GitHub and Hugging Face, both copies downloaded and validated by the workflow. Downloaded again without logging in: all seven files byte-identical to the build |
| CORS on our own files | Hugging Face answers a range request with `206` and `access-control-allow-origin: *`; GitHub release downloads send no such header. The dashboard reads from Hugging Face |
| Statistics and build cost | In [dataset.md](../dataset.md) |
| Weekly growth by hand ([run](https://github.com/tisrisu/ci-time-machine/actions/runs/50681934139), 2026-12-20) | No new commits: all four branches were still at v1.0's last commit, so the plan was empty and nothing was published, as designed. The v1.1 check waits until a source project has new commits |
| Weekly growth by hand, second try ([run](https://github.com/tisrisu/ci-time-machine/actions/runs/51036615240), 2026-12-22) | Failed in the merge, nothing published: 4 new networkx commits fit in one shard, and `download-artifact` leaves out the shard's folder when only one artifact matches, so the merge did not find them. Fixed in the workflow. The same shard merged on the laptop: all v1.0 rows unchanged, 4 commits and 45 mutants added, `ctm validate` passes |
| Weekly growth by hand, third try ([run](https://github.com/tisrisu/ci-time-machine/actions/runs/51055143027), 2026-12-22) | Done in 38 minutes: [v1.1](https://github.com/tisrisu/ci-time-machine/releases/tag/dataset-v1.1) published. All v1.0 rows unchanged in every table; only the 4 new networkx commits added, with 45 mutants. The GitHub and Hugging Face copies are byte-identical and `ctm validate` passes |
| Rebuild with correct networkx labels ([run](https://github.com/tisrisu/ci-time-machine/actions/runs/51239295791), 2026-12-23) | Done in 1 hour 58 minutes: all 60 jobs and the merge passed. 1,200 of 1,200 commits healthy, 7,480 mutants, 7,270 labelled, 101 timeouts (1.4%). `ctm validate` passes with the two new rules. networkx catches 79.9%; 1,497 of its mutants went from `survived` to `caught`. Apart from the unreliable click test and timeouts, the labels of the other three repos are the same as in 1.1 |
| Release v2.0 ([run](https://github.com/tisrisu/ci-time-machine/actions/runs/51288537137), 2026-12-23) | Done in 89 seconds. Both copies downloaded again without logging in: all seven files byte-identical to the validated build |

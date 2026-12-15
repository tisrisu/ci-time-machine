# Phase 1: Environment time travel

Goal and "done when" list are in [phases.md](phases.md#phase-1-environment-time-travel). This file is the task list and the record of checks.

## Decisions

- **Which Python.** CPython versions uv can install start at 3.8, so that is the floor. For a commit, the candidates are the versions released at least 180 days before the commit date. A brand-new Python often has no wheels yet for the packages of that time, so a grace period avoids building half the world from source. The candidates are narrowed by the project's own metadata at that commit (`requires-python`, `Programming Language :: Python :: 3.x` classifiers, `tox.ini` env names), newest first. If the narrowing leaves nothing, the unnarrowed list is used. The first two candidates are tried, in order.
- **Install chain.** Each strategy installs into a fresh environment, with every package pinned to the commit date through `--exclude-newer`:
  1. `editable`: `-e .[extras]` plus requirement files and test dependencies;
  2. `deps-only`: the project's declared dependencies (`-r pyproject.toml`, `setup.cfg` or `setup.py`) plus requirement files and test dependencies, with the import root put on `PYTHONPATH`. This is the fix for old setuptools without editable support;
  3. `requirements`: only requirement files and test dependencies, with the import root on `PYTHONPATH`.

  The first strategy whose environment can collect the tests wins. Every attempt is recorded.
- **Requirement files.** Taken from the repo config if listed. Otherwise the first existing match of the usual names (`requirements/tests.txt`, `requirements/test.txt`, `requirements-test.txt`, `requirements-tests.txt`, `test-requirements.txt`, `requirements/dev.txt`, `requirements-dev.txt`, `dev-requirements.txt`).
- **pytest options always passed.** `-p no:cacheprovider` (keeps the work tree clean) and `-p no:randomly` (pytest-randomly reorders tests and would break both baselines and later the ordering policies).
- **Where screening runs.** On the laptop (Windows). Dataset builds in Phase 3 run on Linux runners. Install rates are expected to be close but are measured again on Linux in Phase 3; this is written into `docs/repos.md`.
- **Tests that need the network** (installing pytest from PyPI into a fixture project) are marked `network` and run in CI, which has network access.

## Tasks

| # | Task | Files | Check |
|---|---|---|---|
| 1 | Repo config format and validation | `src/ctm/config.py`, `repos/*.toml` | `tests/test_config.py` |
| 2 | Test runner: pytest with JUnit, timeout, outcomes, durations, overhead, baseline twice, flaky | `src/ctm/runner.py` | `tests/test_runner.py` (fixture JUnit files incl. errors, skips, xfail, xpass) |
| 3 | Python by date | `src/ctm/envs.py` | `tests/test_envs.py` (table of cases) |
| 4 | Install chain with records | `src/ctm/envs.py` | fake command runner: editable fails, deps-only wins; all fail; second Python tried |
| 5 | Commit sampling and repo checkout | `src/ctm/history.py` | `tests/test_history.py` (even spread, since-date, first-parent) |
| 6 | `ctm screen` with workers, resume, JSONL output, summary | `src/ctm/screen.py`, `src/ctm/cli.py` | unit tests on summary; network test on a fixture repo end to end |
| 7 | Screen five fast candidates and a long-suite shortlist (networkx, attrs, black), 30 commits each since 2023-12-15 | `repos/*.toml`, `data/screen/*.jsonl` (not committed) | numbers in `docs/repos.md` |
| 8 | The 2020 click commit `6bdbea0d0000` installs with no manual steps | none | `ctm screen click --commits 6bdbea0d0000` output recorded |
| 9 | `docs/repos.md` | `docs/repos.md` | review |

## Record of checks

Checked on 2026-12-15 (Windows, Python 3.13, uv 0.9.24).

| Check | Result |
|---|---|
| `ruff format --check .` | 24 files already formatted |
| `ruff check .` | all checks passed |
| `pyright` (strict) | 0 errors |
| `pytest --cov` (network tests included) | 81 passed, 97.37% coverage (gate 90%) |
| `python scripts/trace_scan.py`, plus the same words over new untracked files | 0 hits |
| All `repos/*.toml` load through `load_config` | 8 of 8 |
| CI run 49535763532 on the PR (ubuntu, Python 3.13.18) | green: 81 passed in 7.42 s, 97.37% coverage, trace scan 0 hits |
| Task 7: screening, 8 candidates x 30 commits since 2023-12-15 | numbers in [docs/repos.md](../repos.md) |
| Task 8: `ctm screen click --commits 6bdbea0d0000` | installed, Python 3.8, deps-only, 307 tests, 281 passed, 26 skipped, pass ratio 1.0, 6.7 s |

**Done when, checked:**

- Chosen repos click, marshmallow, more-itertools (fast) and networkx (long suite): each 30 of 30 commits installed and healthy, 100% in the earliest year. Required: 85%.
- The 2020 click commit installs with no manual steps: yes (task 8).
- `docs/repos.md` records every candidate (eight, not five) with numbers and the reason for each pick or drop: yes.

**Changes during the phase:**

- The healthy rule compared test counts with both neighbours; suites grow, so it now only fails a drop of more than 20% from the previous sample.
- Three more long-suite candidates were screened (attrs, black, networkx) instead of one.
- marshmallow got `test_deps` `pytz`, `simplejson`, `tzdata`; rich got `attrs`, `setuptools`. Without them every commit failed at collection.
- Every atomicwrites release was re-uploaded on 2022-07-09, which made old pytest unsatisfiable under `--exclude-newer`; such packages get their own cut-off (`REUPLOADED` in `envs.py`).

**Owner walkthrough:** pending, before the PR is merged.

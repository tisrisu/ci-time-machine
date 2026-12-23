---
pretty_name: CI Time Machine
license:
  - bsd-3-clause
  - mit
tags:
  - software-testing
  - test-selection
  - mutation-testing
  - python
configs:
  - config_name: commits
    data_files: commits.parquet
  - config_name: mutants
    data_files: mutants.parquet
  - config_name: kills
    data_files: kills.parquet
  - config_name: tests
    data_files: tests.parquet
  - config_name: coverage
    data_files: coverage.parquet
  - config_name: repos
    data_files: repos.parquet
---

# CI Time Machine dataset

Which tests catch which bugs, measured commit by commit on real Python projects. For each commit, the project was installed as it was on that date, its test suite was run twice, and small bugs (mutants) were planted one at a time in the lines the commit changed. The dataset records which tests caught each bug. It is made for comparing test-selection strategies: how much of a test suite has to run to catch most bugs?

Built by [tisrisu/ci-time-machine](https://github.com/tisrisu/ci-time-machine).

## Tables

| Table | One row per | Main columns |
|---|---|---|
| `commits` | commit | `position` in the branch's history, date, Python version, install and baseline result, suite and overhead seconds |
| `tests` | commit and test | outcome in both clean runs, `flaky`, seconds |
| `mutants` | planted bug | file, line, `kind` (`new` or `modified` line), operator, line `before` and `after`, `status`, number of `catchers` |
| `kills` | bug and test that caught it | `mutant_id`, `test_id` |
| `coverage` | commit, test and file | `lines` run by that test, such as `3-9,12`; an empty `test_id` means lines run at import |
| `repos` | source project | URL, branch, hash of the build settings |

`repo` and `sha` join all tables; `mutant_id` joins `mutants` and `kills`. `manifest.json` holds row counts, commit ranges and the SHA-256 of every file.

## Versions

Do not use 1.0 and 1.1 for networkx: 1,789 of its bugs are marked `survived` although tests cover their line and none was run. Test ids of networkx and more-itertools in those versions contain a build folder. Version 2.0 is rebuilt from scratch, and later versions add to it.

## How to read it

- A test *catches* a bug if it failed with the bug in place and passed in both clean runs.
- `survived` means no test caught the bug. `timeout` and `no-report` mean there is no complete test result, so there is no label; leave those rows out.
- Commits that changed no source line have no mutants.
- At most `mutant_cap` bugs are planted per commit (see the manifest). Above that, a sample seeded with the commit's hash is used.

## Limits

- One click test, `test_echo_via_pager`, fails at random. It changed about 1% of click's labels between two builds.
- Planted bugs are small, single-line changes. Real bugs are often larger.
- On projects with long suites, a bug is run only against the test files that cover its line.
- Seconds come from shared cloud machines that run several suites at once. Compare them within a commit, not across projects.
- Four well-tested libraries are not all Python projects.

## Licences

The `before` and `after` columns hold single lines of the source projects, under those projects' licences: click (BSD-3-Clause, Pallets), networkx (BSD-3-Clause, NetworkX Developers), marshmallow (MIT, Steven Loria and contributors), more-itertools (MIT, Erik Rose).

## Numbers for this version


# Source repos

Which repos the dataset is built from, and why. Every candidate was screened with `ctm screen <name> --sample 30 --since 2023-12-15 --workers 3`: 30 first-parent commits spread evenly over the last three years, each installed as of its own date and run twice.

Repos were chosen on install rate and suite health only, before any test-selection policy was run on them.

## Chosen

| Repo | Kind | Why |
|---|---|---|
| `pallets/click` | fast | 30/30 healthy, editable install every time, steady activity (291 commits in the period), the probe repo. |
| `marshmallow-code/marshmallow` | fast | 30/30 healthy, fastest suite (4.1 s), active (342 commits). |
| `more-itertools/more-itertools` | fast | 30/30 healthy, active (297 commits), a different style of code (small pure iterator functions). |
| `networkx/networkx` | long suite | 30/30 healthy, by far the most tests (6,254 typical), 177 s suite, most active (947 commits). Many tests per change makes test selection matter most. |

## Screening numbers

Medians over the healthy commits. "Healthy" means the suite collected, at least 95% of tests passed in both runs, and the test count was no more than 20% below the previous sample. "First year" is the oldest 12 months of the period.

| Repo | Commits in period | Installed | Healthy | Healthy, first year | Tests | Suite s | Overhead s | Install strategies | Pythons used | Decision |
|---|---|---|---|---|---|---|---|---|---|---|
| click | 291 | 100% | 100% | 100% | 1,330 | 9.6 | 5.0 | editable 30 | 3.11–3.14 | chosen |
| jinja | 45 | 100% | 100% | 100% | 876 | 6.8 | 4.0 | editable 30 | 3.11–3.13 | dropped |
| marshmallow | 342 | 100% | 100% | 100% | 1,187 | 4.1 | 3.4 | editable 30 | 3.11–3.14 | chosen |
| more-itertools | 297 | 100% | 100% | 100% | 687 | 14.1 | 2.8 | editable 30 | 3.11–3.14 | chosen |
| rich | 191 | 100% | 93% | 86% | 902 | 12.7 | 4.8 | editable 30 | 3.11–3.14 | dropped |
| attrs | 492 | 100% | 100% | 100% | 1,410 | 170.8 | 11.7 | editable 29, deps-only 1 | 3.11–3.14 | reserve long suite |
| black | 809 | 100% | 100% | 100% | 438 | 138.4 | 6.0 | editable 30 | 3.11–3.14 | dropped |
| networkx | 947 | 100% | 100% | 100% | 6,254 | 177.4 | 28.8 | editable 14, requirements 15, deps-only 1 | 3.11–3.14 | chosen |

## Why the others were dropped

- **jinja.** Healthy, but its main branch has had no commits since 2025-06-14, so only 45 commits fall in the period and there is nothing new for the weekly job.
- **rich.** Two commits from 2024-07-01 pass only 93.8% of tests (rendering tests fail in both runs), and four more have one to three steady failures. Usable, but the three chosen fast repos are cleaner.
- **attrs.** Fine on every count. Kept as the reserve long-suite repo if networkx causes trouble in Phase 3.
- **black.** Fine, but its suite has few tests (438) for its run time, so test selection has less room to help than on networkx.

## Notes for later phases

- **Test ids that change between runs.** One marshmallow test puts the current time into its parametrized id (`test_invalid_datetime_deserialization[12-15-2026 16:59:29]`). The two baseline runs then see different ids, so every marshmallow commit shows four "flaky" tests that are not flaky. Phase 3 normalises test ids (design section on test identity) before flaky detection counts.
- **networkx and `pytest-mpl`.** In 2023–2025 the editable install collects with an error (`'mpl_image_compare' not found`) because the image-comparison plugin is only in the requirement files. The `requirements` strategy then wins, with the source on `PYTHONPATH`. Adding `pytest-mpl` to `test_deps` would let the editable install win; decide in Phase 3.
- **click and pytest 9.1.** From 2026-06 on, click commits fail to collect under pytest 9.1 (a parametrize deprecation turned into an error by click's `filterwarnings = error`). `repos/click.toml` caps `pytest<9.1`; click's own lock file pins 9.0.2.
- **Test-only dependencies in configs.** marshmallow needs `pytz`, `simplejson` and `tzdata` (Windows has no system time-zone data), and rich needs `attrs` and `setuptools` (`pkg_resources`). These are in `repos/*.toml` as `test_deps`.
- **Old commits.** The 2020 click commit `6bdbea0d0000` that failed in the probe now installs with no manual steps: Python 3.8, `deps-only` (old setuptools has no editable support), 307 tests, 281 passed, 26 skipped, 6.7 s.
- **Where these numbers come from.** Screening ran on a Windows laptop. The dataset is built on Linux runners in Phase 3, where install rates and suite times are measured again.

# Phase 0: Setup

Goal and "done when" list are in [phases.md](phases.md#phase-0-setup). This file is the task list and the record of checks.

## Decisions

- License: Apache-2.0 (suggested in phases.md; the owner can change it before the first push).
- Only the modules Phase 0 needs are created (`cli`, `history`, `mutate`). The rest of the layout in design section 17 is added by the phase that first fills it, so there are no empty placeholder files.
- Build backend: `uv_build`, the uv default.

## Tasks

| # | Task | Files | Check |
|---|---|---|---|
| 1 | uv project, Python 3.13, dev tools | `pyproject.toml`, `uv.lock`, `.python-version` | `uv sync` |
| 2 | CLI with `--version` | `src/ctm/__init__.py`, `src/ctm/cli.py` | `tests/test_cli.py` |
| 3 | Diff parsing: changed lines per file from `git diff -U0` | `src/ctm/history.py` | `tests/test_history.py` (fixture diff, real git repo in a temp folder) |
| 4 | Mutation operators from the probe | `src/ctm/mutate.py` | `tests/test_mutate.py` (probe self-test as tests, plus hypothesis property tests) |
| 5 | Tooling-trace scan over tracked files and commit messages | `scripts/trace_scan.py` | `tests/test_trace_scan.py` |
| 6 | CI: ruff, pyright, pytest with coverage, trace scan | `.github/workflows/ci.yml` | green on first push |
| 7 | Repo files | `LICENSE`, `.gitignore`, `.editorconfig`, `README.md` | review |

## Changes from the probe code

- `changed_lines` is split into a pure parser (`parse_diff`) and a thin git wrapper, so the parser is tested without git.
- Mutants are a small dataclass instead of a tuple.
- Source folders are a parameter instead of the fixed `src/`.
- Only expression nodes are mutated, duplicate mutants are dropped, and more replacement kinds get parentheses (unary operators, conditional expressions, lambdas), so a mutant never changes how its neighbours group.

## Record of checks

Local run, 2026-12-15, Windows, Python 3.13.9, uv 0.9.24:

| Check | Result |
|---|---|
| `uv run ruff check` | All checks passed |
| `uv run ruff format --check` | 14 files already formatted |
| `uv run pyright` (strict) | 0 errors, 0 warnings |
| `uv run pytest --cov` | 22 passed; coverage 96.35% (gate 90%) |
| `uv run ctm --version` | `ctm 0.1.0` |
| Trace scan (grep over the working tree) | no hits |
| CI on GitHub (ubuntu-26.04) | run 49401457464 green: ruff, format, pyright 0 errors, 22 passed at 96.35% coverage, trace scan 0 hits |

Uncovered lines: `mutate.py` 97 and 100-101 (duplicate mutant and the syntax-error guard after a mutation); neither is reached by current operators. Kept as guards.

Actions in CI are pinned to full commit SHAs (`actions/checkout` v7.0.1, `astral-sh/setup-uv` v10.4.2). The first push failed because setup-uv publishes no `v10` major tag; pinning by SHA fixed that and also stops a moved tag from changing what runs.

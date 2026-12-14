# CI Time Machine: summary

The short version of the plan. The full plan is in [design.md](design.md) and [phases.md](phases.md).

## What it is

Every time a programmer changes code, a robot runs all the tests. On big projects that takes a long time, and teams guess at ways to run fewer tests without knowing what those guesses cost.

CI Time Machine answers the question with history. It takes real projects, goes back through their past changes, and plants small fake bugs in exactly the lines each change touched. It runs every test to see which ones catch each bug. Then it replays different "which tests first" strategies through that history, never letting a strategy peek at the future, and scores them: how much test time each one needs to catch how many bugs.

Three things come out of it:

- **An open dataset** of planted bugs and the tests that catch them, for three real Python projects, growing every week.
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
| 0 | Setup | Repo, tooling, CI, probe code under tests | built and checked locally; waiting for first push |
| 1 | Environment time travel | Old commits install; repos chosen by numbers, incl. one long suite | not started |
| 2 | Labelling engine and first result | Reproducible dataset for one repo, first chart in README | not started |
| 3 | Dataset at scale | Dataset v1 published, growth job proven | not started |
| 4 | Policies and backtest | All strategies vs a ceiling, splits, leak guards, first eval | not started |
| 5 | Learned ranker | Deployable ML ranker compared honestly with ablations | not started |
| 6 | LLM layer | CI-log triage and grounded explanations, measured | not started |
| 7 | GitHub Action | Fork-safe comments on real PRs in a demo repo, threat model | not started |
| 8 | Dashboard | Public site with charts and commit explorer | not started |
| 9 | Real failures and hardening | Real bugs checked, security review | not started |
| 10 | Launch | README, video, releases, posts | not started |

## What you will be asked to do

| Phase | Your part |
|---|---|
| 0 | Create the GitHub repo, confirm the license |
| 3 | Make a free Hugging Face account and token |
| 6 | Make free Groq and Gemini keys, install Ollama, label 100 CI logs (about 90 minutes) |
| 7 | Create the demo repo, open and merge a few PRs, open one PR from a second account's fork |
| 8 | Pick a visual direction from three mockups |
| 10 | Choose voice-over or captions, choose where to post, approve all public text |
| Every phase | Run the git commands given at the checkpoint, and say go for the next phase |

## Progress notes

Added at the end of each phase: what was built, what was left out, anything surprising.

(None yet.)

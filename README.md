# CI Time Machine

Replays a Python project's real history to measure test-selection strategies. It plants small bugs in the lines each past commit changed, records which tests catch them, and scores each strategy by how much test time it needs to catch how many bugs, without ever letting a strategy see the future.

Work in progress. The plan is in [docs/plan](docs/plan/summary.md).

"""What the ranker knows about each test of a commit. Everything comes from `Past` and `Change`."""

import bisect
import math

from ctm.policies import coverage_steps, history_scores, import_steps, name_scores
from ctm.replay import Change, Past

GROUPS = {
    "coverage": ("lines", "lines_share", "function_lines", "file_lines", "others_on_lines"),
    "imports": ("import_steps",),
    "names": ("name_match",),
    "time": ("seconds", "faster_tests"),
    "change": ("changed_lines", "new_share", "changed_files"),
    "history": ("caught_here", "since_catch"),
}
# A user's repo has no planted bugs, so no history of them.
DEPLOYABLE = tuple(group for group in GROUPS if group != "history")


def features(past: Past, change: Change) -> dict[str, list[float]]:
    """{feature: its value for each of the commit's tests}; nan where there is none."""
    tests = change.tests
    lines, function_lines, file_lines = coverage_steps(past, change)
    imports, names = import_steps(change), name_scores(change)
    times = sorted(past.seconds[t] for t in tests if t in past.seconds)
    caught = history_scores(past, change)
    last = {t: c.position for c in past.catches for t in c.shares}  # catches: oldest first
    changed = sum(map(len, change.lines.values()))

    def per_commit(value: float) -> list[float]:
        return [value] * len(tests)

    return {
        "lines": [lines.get(t, 0) for t in tests],
        "lines_share": [lines.get(t, 0) / max(changed, 1) for t in tests],
        "function_lines": [function_lines.get(t, 0) for t in tests],
        "file_lines": [file_lines.get(t, 0) for t in tests],
        "others_on_lines": per_commit(sum(n > 0 for n in lines.values()) / len(tests)),
        "import_steps": [imports.get(t, math.nan) for t in tests],
        "name_match": [names.get(t, 0) for t in tests],
        "seconds": [past.seconds.get(t, math.nan) for t in tests],
        "faster_tests": [
            bisect.bisect_left(times, past.seconds[t]) / len(times)
            if t in past.seconds
            else math.nan
            for t in tests
        ],
        "changed_lines": per_commit(changed),
        "new_share": per_commit(change.new_lines / max(changed, 1)),
        "changed_files": per_commit(len(change.lines)),
        "caught_here": [caught.get(t, 0) for t in tests],
        "since_catch": [change.position - last[t] if t in last else math.nan for t in tests],
    }

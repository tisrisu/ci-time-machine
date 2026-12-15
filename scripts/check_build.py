"""Phase 2 checks on a finished build, and optionally a repeat build of some of its commits.

Usage: uv run python scripts/check_build.py <dataset v1 folder> [<repeat build v1 folder>]
"""

import json
import sys
from pathlib import Path

from ctm.dataset import compare_builds, read


def main(full: Path, again: Path | None) -> None:
    commits = read(full, "commits").to_pylist()
    size = (full / "coverage.parquet").stat().st_size
    report: dict[str, object] = {
        "commits": len(commits),
        "installed": sum(bool(c["install_ok"]) for c in commits),
        "clean_baseline": sum(bool(c["baseline_ok"]) for c in commits),
        "mutant_left_in_tree": sum(not c["tree_clean"] for c in commits),
        "mutants": read(full, "mutants").num_rows,
        "coverage_mb_per_100_commits": round(size / 1e6 * 100 / max(len(commits), 1), 2),
    }
    if again is not None:
        report["repeat"] = compare_builds(full, again)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]) if len(sys.argv) > 2 else None)

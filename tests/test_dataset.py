import json
from pathlib import Path

import pytest

from ctm.dataset import (
    SCHEMAS,
    TABLES,
    compare_builds,
    merge,
    read,
    same_tables,
    sha256_file,
    shard_done,
    to_table,
    write_shard,
)


def commit_row(sha: str, position: int, seconds: float = 1.0) -> dict[str, object]:
    return {
        "repo": "r", "sha": sha, "parent": "p", "position": position,
        "committed_at": "2024-01-01T00:00:00+00:00", "changed_files": 1, "changed_lines": 2,
        "python": "3.12", "strategy": "editable", "install_ok": True, "baseline_ok": True,
        "tests": 3, "mutants": 1, "tree_clean": True,
        "baseline_seconds": seconds, "overhead_seconds": 0.5,
    }  # fmt: skip


def mutant_row(sha: str, mid: str, seconds: float = 2.0) -> dict[str, object]:
    return {
        "repo": "r", "sha": sha, "mutant_id": mid, "file": "src/m.py", "line": 2,
        "kind": "new", "operator": "compare", "before": "a", "after": "b",
        "status": "caught", "tests_run": 3, "catchers": 1, "seconds": seconds,
    }  # fmt: skip


def shard(folder: Path, sha: str, position: int, seconds: float = 1.0) -> Path:
    write_shard(
        folder / sha,
        {
            "commits": [commit_row(sha, position, seconds)],
            "mutants": [mutant_row(sha, "m2", seconds), mutant_row(sha, "m1", seconds)],
            "kills": [{"repo": "r", "sha": sha, "mutant_id": "m1", "test_id": "t::a"}],
            "coverage": [{"repo": "r", "sha": sha, "test_id": "t::a", "file": "f", "lines": "1-3"}],
        },
    )
    return folder / sha


def test_schema_rejects_wrong_types() -> None:
    with pytest.raises((TypeError, ValueError)):
        to_table("kills", [{"repo": "r", "sha": 1, "mutant_id": "m", "test_id": "t"}])


def test_shard_rows_sorted_and_marked_done(tmp_path: Path) -> None:
    folder = shard(tmp_path, "a", 0)
    assert shard_done(folder)
    assert read(folder, "mutants")["mutant_id"].to_pylist() == ["m1", "m2"]
    assert read(folder, "tests").num_rows == 0  # missing tables written empty
    assert read(folder, "tests").schema == SCHEMAS["tests"]


def test_merge_and_manifest(tmp_path: Path) -> None:
    shards = [shard(tmp_path / "s", "b", 1), shard(tmp_path / "s", "a", 0)]
    repos = [{"repo": "r", "url": "u", "branch": "main", "config_hash": "h"}]
    manifest = merge(shards, repos, tmp_path / "out", {"mutant_cap": 200})
    assert manifest["schema_version"] == 1 and manifest["mutant_cap"] == 200
    assert manifest["rows"] == {
        "repos": 1, "commits": 2, "tests": 0, "mutants": 4, "kills": 2, "coverage": 2
    }  # fmt: skip
    assert read(tmp_path / "out", "commits")["sha"].to_pylist() == ["a", "b"]  # by position
    on_disk = json.loads((tmp_path / "out" / "manifest.json").read_text())
    hashes = on_disk["sha256"]
    assert set(hashes) == {f"{t}.parquet" for t in TABLES}
    for name, digest in hashes.items():
        assert sha256_file(tmp_path / "out" / name) == digest
    assert read(tmp_path / "out", "repos").num_rows == 1


def test_same_tables_ignores_timing(tmp_path: Path) -> None:
    repos = [{"repo": "r", "url": "u", "branch": "main", "config_hash": "h"}]
    merge([shard(tmp_path / "s1", "a", 0, 1.0)], repos, tmp_path / "o1", {})
    merge([shard(tmp_path / "s2", "a", 0, 9.0)], repos, tmp_path / "o2", {})
    assert all(same_tables(tmp_path / "o1", tmp_path / "o2").values())
    write_shard(tmp_path / "s3" / "a", {"commits": [commit_row("a", 0)]})
    merge([tmp_path / "s3" / "a"], repos, tmp_path / "o3", {})
    result = same_tables(tmp_path / "o1", tmp_path / "o3")
    assert result["commits"] and not result["mutants"]
    assert all(same_tables(tmp_path / "o1", tmp_path / "o3", shas=["zzz"]).values())


def test_compare_builds(tmp_path: Path) -> None:
    repos = [{"repo": "r", "url": "u", "branch": "main", "config_hash": "h"}]

    def build(name: str, statuses: dict[str, str], seconds: float, extra: bool) -> Path:
        shards: list[Path] = []
        for sha in ["a", "b"] if extra else ["a"]:
            rows = [mutant_row(sha, mid, seconds) | {"status": st} for mid, st in statuses.items()]
            position = ord(sha) if extra else 0  # a smaller build numbers its commits from 0
            write_shard(
                tmp_path / name / sha,
                {"commits": [commit_row(sha, position, seconds)], "mutants": rows},
            )
            shards.append(tmp_path / name / sha)
        merge(shards, repos, tmp_path / name / "v1", {})
        return tmp_path / name / "v1"

    full = build("full", {"m1": "caught", "m2": "timeout", "m3": "survived"}, 1.0, True)
    again = build("again", {"m1": "caught", "m2": "caught", "m3": "survived"}, 7.0, False)
    result = compare_builds(full, again)
    assert result["commits"] == 1  # only the shared commit
    assert all(result["same"].values())  # type: ignore[union-attr]
    assert (result["mutants"], result["timeout_flips"]) == (3, 1)
    other = build("other", {"m1": "survived", "m2": "timeout", "m3": "survived"}, 1.0, False)
    assert compare_builds(full, other)["same"] == {  # type: ignore[comparison-overlap]
        "commits": True, "tests": True, "mutants": False, "kills": True, "coverage": True
    }  # fmt: skip

"""Planning, building in shards, merging and validating, with the test runs faked."""

import json
import os
import shutil
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ctm import build as build_module
from ctm.build import ShardError, build, build_shards, merge_repos
from ctm.cli import app
from ctm.config import RepoConfig
from ctm.dataset import TABLES, Row, read, sha256_file, to_table, write_shard
from ctm.history import Commit, first_parent_commits
from ctm.label import Cache
from ctm.shards import assign, count_mutants, plan_shards, planned_commits
from ctm.validate import check_rules, validate


def test_assign_balances_and_covers_everything() -> None:
    weights = [100, 10, 10, 10, 10, 60, 40]
    shard_of = assign(weights, 80)  # 240 in total: three shards
    assert set(shard_of) == {0, 1, 2}
    loads = [sum(w for w, s in zip(weights, shard_of, strict=True) if s == i) for i in range(3)]
    assert sorted(loads) == [70, 70, 100]
    assert assign([5, 5], 1) == [0, 1]  # never more shards than commits
    assert assign([5], 100) == [0]


def git(repo: Path, *args: str, day: int = 1) -> None:
    env = {**os.environ, "GIT_COMMITTER_DATE": f"2025-06-0{day}T12:00:00+00:00"}
    subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True)


def make_clone(root: Path) -> Path:
    """A clone with a root commit and five commits; only odd ones touch source lines."""
    origin = root / "origin"
    (origin / "src").mkdir(parents=True)
    git(origin, "init", "-q", "-b", "main")
    git(origin, "config", "user.email", "t@example.com")
    git(origin, "config", "user.name", "t")
    git(origin, "commit", "-q", "--allow-empty", "-m", "root")
    for i in range(1, 6):
        name = "src/m.py" if i % 2 else "notes.txt"
        (origin / name).write_text(f"def f(a):\n    return a < {i}\n")
        git(origin, "add", ".")
        git(origin, "commit", "-qm", str(i), day=i + 1)
    git(root, "clone", "-q", str(origin), "clone")
    return root / "clone"


def test_positions_count_from_the_root(tmp_path: Path) -> None:
    clone = make_clone(tmp_path)
    commits = first_parent_commits(clone, "origin/main")
    assert [c.position for c in commits] == [1, 2, 3, 4, 5]
    assert first_parent_commits(clone, "origin/main", "2025-06-01T00:00:00Z") == commits
    assert first_parent_commits(clone, "origin/main", "2025-06-05T00:00:00Z") == commits[3:]


def test_plan_covers_each_commit_once(tmp_path: Path) -> None:
    clone = make_clone(tmp_path)
    cfg = RepoConfig(name="tiny", url="u", suite_seconds=100)
    newest = first_parent_commits(clone, "origin/main")[-1]
    assert count_mutants(clone, cfg, newest) > 1
    assert count_mutants(clone, RepoConfig(name="t", url="u", mutant_cap=1), newest) == 1
    plan = json.loads(json.dumps(plan_shards([(cfg, clone)], 4, 600)))
    everything = planned_commits(plan, "tiny")
    assert everything == first_parent_commits(clone, "origin/main")[-4:]
    jobs = [j["shard"] for j in plan["matrix"]["include"]]
    assert len(jobs) > 1
    split = [c for s in jobs for c in planned_commits(plan, "tiny", s)]
    assert sorted(c.position for c in split) == [2, 3, 4, 5]


def test_plan_refuses_too_many_jobs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clone = make_clone(tmp_path)
    monkeypatch.setattr("ctm.shards.MAX_JOBS", 2)
    with pytest.raises(ValueError, match="limit is 2"):
        plan_shards([(RepoConfig(name="tiny", url="u"), clone)], 5, 1)


def test_plan_after_an_earlier_dataset(tmp_path: Path) -> None:
    clone = make_clone(tmp_path)
    cfg = RepoConfig(name="tiny", url="u")
    commits = first_parent_commits(clone, "origin/main")

    def grow(last: str, limit: int = 100) -> list[int]:
        plan = plan_shards([(cfg, clone)], limit, 600, {"tiny": last})
        return [c.position for c in planned_commits(plan, "tiny")] if plan["repos"] else []

    assert grow(commits[1].sha) == [3, 4, 5]
    assert grow(commits[1].sha, 2) == [3, 4]  # the oldest first: no gap
    assert grow(commits[-1].sha) == []
    with pytest.raises(ValueError, match="no longer on main"):
        grow("gone")


def fake_commit(
    clone: Path, cfg: RepoConfig, commit: Commit, slot: Path, cache: Cache
) -> dict[str, list[Row]]:
    key: Row = {"repo": cfg.name, "sha": commit.sha}
    mid = f"{cfg.name}-{commit.sha}"
    return {
        "commits": [
            key
            | {
                "parent": commit.parent, "position": commit.position,
                "committed_at": commit.time.isoformat(), "changed_files": 1, "changed_lines": 2,
                "python": "3.13", "strategy": "editable", "install_ok": True, "baseline_ok": True,
                "tests": 2, "mutants": 2, "tree_clean": True, "baseline_seconds": 1.0,
                "overhead_seconds": 0.5,
            }
        ],
        "tests": [
            key | {"test_id": t, "outcome_1": "passed", "outcome_2": o, "flaky": o != "passed",
                   "seconds": 0.1}
            for t, o in (("t::a", "passed"), ("t::b", "failed"))
        ],
        "mutants": [
            key
            | {
                "mutant_id": f"{mid}-{status}", "file": "src/m.py", "line": 2, "kind": "new",
                "operator": "compare", "before": "a", "after": "b", "status": status,
                "tests_run": 2, "catchers": n, "seconds": 1.0,
            }
            for status, n in (("caught", 1), ("survived", 0))
        ],
        "kills": [key | {"mutant_id": f"{mid}-caught", "test_id": "t::a"}],
        "coverage": [key | {"test_id": "t::a", "file": "src/m.py", "lines": "2"}],
    }  # fmt: skip


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """Two repos built in shards and merged into `data`, plus one of them built in one go."""
    tmp_path = tmp_path_factory.mktemp("built")
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(build_module, "build_commit", fake_commit)
    clone = make_clone(tmp_path)
    configs = [RepoConfig(name=n, url="u", suite_seconds=100) for n in ("aa", "bb")]
    plan = plan_shards([(c, clone) for c in configs], 5, 600)
    run = tmp_path / "run"
    cache = Cache(run / "cache")
    for job in plan["matrix"]["include"]:
        cfg = next(c for c in configs if c.name == job["repo"])
        commits = planned_commits(plan, cfg.name, job["shard"])
        build_shards(clone, cfg, commits, run / cfg.name, cache, tmp_path / "w", 2, lambda s: None)
    parts = [
        (c, cs, [run / c.name / x.sha for x in cs])
        for c in configs
        for cs in [planned_commits(plan, c.name)]
    ]
    merge_repos(parts, tmp_path / "data")

    build(clone, configs[0], parts[0][1], tmp_path / "one", tmp_path / "w", 1, lambda s: 0)
    merge_repos(parts[:1], tmp_path / "sharded")
    yield tmp_path
    monkeypatch.undo()


@pytest.fixture
def dataset(built: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(built / "data", tmp_path / "data"))


def test_sharded_build_equals_one_local_build(built: Path) -> None:
    a, b = (json.loads((built / d / "manifest.json").read_text()) for d in ("sharded", "one/v1"))
    assert a == b
    assert read(built / "data", "commits").num_rows == 10


def test_merge_needs_every_commit(tmp_path: Path) -> None:
    commits = first_parent_commits(make_clone(tmp_path), "origin/main")
    with pytest.raises(ShardError, match="5 commits not built"):
        merge_repos(
            [(RepoConfig(name="r", url="u"), commits, [tmp_path / "none"] * 5)], tmp_path / "x"
        )


@pytest.mark.parametrize("table", ["commits", "tests", "mutants", "kills", "coverage"])
def test_merge_refuses_rows_of_another_commit(tmp_path: Path, table: str) -> None:
    clone = make_clone(tmp_path)
    cfg = RepoConfig(name="r", url="u")
    commit, other = first_parent_commits(clone, "origin/main")[:2]
    folder, cache = tmp_path / "s", Cache(tmp_path / "c")
    tables = fake_commit(clone, cfg, commit, folder, cache)
    write_shard(folder, tables)
    merge_repos([(cfg, [commit], [folder])], tmp_path / "good")
    tables[table] += fake_commit(clone, cfg, other, folder, cache)[table]
    write_shard(folder, tables)
    with pytest.raises(ShardError, match="rows of another commit"):
        merge_repos([(cfg, [commit], [folder])], tmp_path / "bad")


def rewrite(folder: Path, name: str, change: Callable[[list[Row]], object]) -> None:
    """Change a table and keep the manifest's hash and row count right for it."""
    import pyarrow.parquet as pq

    rows = read(folder, name).to_pylist()
    change(rows)
    path = folder / f"{name}.parquet"
    pq.write_table(to_table(name, rows), path)  # pyright: ignore[reportUnknownMemberType]
    manifest = json.loads((folder / "manifest.json").read_text())
    manifest["rows"][name] = len(rows)
    manifest["sha256"][path.name] = sha256_file(path)
    (folder / "manifest.json").write_text(json.dumps(manifest))


def update(**values: object) -> Callable[[list[Row]], object]:
    return lambda rows: rows[0].update(values)


BROKEN: list[tuple[str, Callable[[list[Row]], object], str]] = [
    ("repos", lambda rows: rows.pop(), "commit of an unknown repo: 5"),
    ("repos", lambda rows: rows.append(rows[0] | {"repo": "cc"}), "repo without commits: 1"),
    ("commits", lambda rows: rows.pop(2), "commit missing inside a repo's range: 1"),
    ("commits", update(tree_clean=False), "mutant left in a source file: 1"),
    ("commits", update(mutants=9), "commit's mutant count is wrong: 1"),
    ("commits", update(tests=9), "commit's test count is wrong: 1"),
    ("commits", lambda rows: rows.pop(), "commit ranges differ from the manifest"),
    ("tests", update(sha="gone"), "test of an unknown commit: 1"),
    ("mutants", update(sha="gone"), "mutant of an unknown commit: 1"),
    ("mutants", update(status="odd"), "unknown status or line kind: 1"),
    ("mutants", update(kind="odd"), "unknown status or line kind: 1"),
    ("mutants", update(status="survived"), "status does not match catchers: 1"),
    ("mutants", update(catchers=3), "catchers differs from the kills table: 1"),
    ("kills", update(mutant_id="gone"), "kill of an unknown mutant: 1"),
    ("kills", update(test_id="t::b"), "kill by a test that did not pass both clean runs: 1"),
    ("coverage", update(sha="gone"), "coverage of an unknown commit: 1"),
    ("tests", update(test_id=".work.r.b0.tree.t::x"), "test id with a build folder in it: 1"),
    (
        "mutants",
        lambda rows: next(r for r in rows if r["status"] == "survived").update(tests_run=0),
        "survived without a run, but a test covers the line: 1",
    ),
    ("coverage", lambda rows: rows.append(rows[0]), "repeated coverage row: 1"),
]


@pytest.mark.parametrize(("table", "change", "problem"), BROKEN, ids=[b[2] for b in BROKEN])
def test_validate_finds(
    dataset: Path, table: str, change: Callable[[list[Row]], object], problem: str
) -> None:
    rewrite(dataset, table, change)
    assert problem in validate(dataset)


def test_validate_good_and_broken_files(dataset: Path) -> None:
    assert validate(dataset) == [] and check_rules(dataset) == []
    runner = CliRunner()
    assert runner.invoke(app, ["validate", str(dataset)]).exit_code == 0

    path = dataset / "manifest.json"
    good = path.read_text()
    path.write_text(json.dumps(json.loads(good) | {"schema_version": 99}))
    assert validate(dataset) == ["schema version 99, not 1"]
    path.write_text(good)

    kills = dataset / "kills.parquet"
    data = kills.read_bytes()
    kills.write_bytes((dataset / "repos.parquet").read_bytes())
    assert validate(dataset) == [
        "kills.parquet: hash differs from the manifest",
        "kills.parquet: wrong columns",
        "kills.parquet: 2 rows, manifest says 10",
    ]
    kills.write_bytes(data[:50])
    assert any("not readable" in p for p in validate(dataset))
    kills.unlink()
    result = runner.invoke(app, ["validate", str(dataset)])
    assert result.exit_code == 1 and "kills.parquet: missing" in result.output
    path.write_text("{")
    [problem] = validate(dataset)
    assert problem.startswith("manifest.json")


def test_cli_plan_build_merge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(build_module, "build_commit", fake_commit)
    make_clone(tmp_path)
    (tmp_path / "repos").mkdir()
    url = (tmp_path / "origin").as_posix()
    (tmp_path / "repos" / "tiny.toml").write_text(f'name = "tiny"\nurl = "{url}"\n')
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()

    def ctm(*args: str) -> tuple[int, str]:
        result = runner.invoke(app, args)
        return result.exit_code, result.output

    code, output = ctm("plan-shards", "tiny", "--commits", "3", "--minutes", "1")
    assert code == 0 and "tiny: 3 commits" in output
    jobs = json.loads(Path("plan.json").read_text())["matrix"]["include"]
    assert len(jobs) > 1
    assert ctm("build-shard", "plan.json", "tiny", "0")[0] == 0
    code, output = ctm("merge", "plan.json", "run", "data")
    assert code == 1 and "not built" in output
    for job in jobs[1:]:
        assert ctm("build-shard", "plan.json", "tiny", str(job["shard"]))[0] == 0
    assert ctm("merge", "plan.json", "run", "data")[0] == 0
    assert ctm("validate", "data") == (0, "data: valid\n")
    code, output = ctm("plan-shards", "tiny", "--base", "data", "--out", "next.json")
    assert (code, output) == (0, "")  # nothing new since


def test_merge_refuses_a_changed_commit_date(tmp_path: Path) -> None:
    clone = make_clone(tmp_path)
    cfg = RepoConfig(name="r", url="u")
    commit = first_parent_commits(clone, "origin/main")[0]
    tables = fake_commit(clone, cfg, commit, tmp_path, Cache(tmp_path))
    tables["commits"][0]["committed_at"] = "| text |"  # would end up in the release notes
    write_shard(tmp_path / "s", tables)
    with pytest.raises(ShardError, match="rows of another commit"):
        merge_repos([(cfg, [commit], [tmp_path / "s"])], tmp_path / "bad")


def test_growth_keeps_old_rows_and_adds_new_commits(tmp_path: Path) -> None:
    clone = make_clone(tmp_path)
    commits = first_parent_commits(clone, "origin/main")
    configs = [RepoConfig(name=n, url="u") for n in ("aa", "bb")]

    def part(cfg: RepoConfig, chosen: list[Commit]) -> tuple[RepoConfig, list[Commit], list[Path]]:
        folders = [tmp_path / cfg.name / c.sha for c in chosen]
        for c, at in zip(chosen, folders, strict=True):
            write_shard(at, fake_commit(clone, cfg, c, at, Cache(tmp_path)))
        return cfg, chosen, folders

    v1, v2 = tmp_path / "v1", tmp_path / "v2"
    merge_repos([part(c, commits[:3]) for c in configs], v1)
    manifest = merge_repos([part(configs[0], commits[3:])], v2, v1)  # bb has nothing new
    assert validate(v2) == []
    for name in TABLES:
        before = read(v1, name)
        assert read(v2, name).slice(0, before.num_rows).equals(before)
    assert manifest["repos"] == {
        "aa": {"commits": 5, "first_commit": commits[0].sha, "last_commit": commits[4].sha,
               "mutant_cap": 200},
        "bb": {"commits": 3, "first_commit": commits[0].sha, "last_commit": commits[2].sha,
               "mutant_cap": 200},
    }  # fmt: skip

    path = v1 / "manifest.json"
    path.write_text(path.read_text().replace('"label_version": 3', '"label_version": 2'))
    with pytest.raises(ShardError, match="another version"):
        merge_repos([part(configs[0], commits[3:])], v2, v1)

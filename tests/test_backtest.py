import json
from pathlib import Path

import pyarrow.parquet as pq
import pytest
from sample_history import ADD, CORE, MISC, OLD_TWICE, SUB, Sample, add_bug, add_test
from typer.testing import CliRunner

from ctm.backtest import Part, Row, backtest, score_repo, summarize
from ctm.cli import app
from ctm.policies import CANDIDATES, ORACLE, PERFECT, POLICIES


def score(sample: Sample, part: Part = "all") -> list[Row]:
    return score_repo(sample.write(part), sample.cfg, sample.clone, part)


def pick(rows: list[Row], **want: object) -> list[Row]:
    return [r for r in rows if all(r[k] == v for k, v in want.items())]


def test_a_commit_scored_by_hand(sample: Sample) -> None:
    # Third commit: SUB (2 s of 4 s) catches the only caught bug, and ran its line before.
    rows = pick(score(sample), sha=sample.shas[2], split="all")
    [test_time] = pick(rows, policy="coverage", clock="test")
    assert (test_time["bugs"], test_time["first"]) == (1, 0.5)
    assert (test_time["catch_30"], test_time["catch_50"]) == (0, 1)
    assert test_time["apfdc"] == pytest.approx((4 - 2 + 1) / 4)
    # With 2 s of start-up the run takes 6 s, and SUB ends at 4 s.
    [full_time] = pick(rows, policy="coverage", clock="full")
    assert full_time["first"] == pytest.approx(4 / 6)
    assert full_time["catch_50"] == 0
    # Suite order: test_add 1 s, test_sub 2 s, ...
    assert pick(rows, policy="all", clock="test")[0]["first"] == 0.75


def test_every_policy_and_clock_is_scored_on_the_same_commits(sample: Sample) -> None:
    rows = pick(score(sample), split="all")
    commits = {
        (p, c): [r["sha"] for r in pick(rows, policy=p, clock=c)]
        for p in [*POLICIES, ORACLE, PERFECT]
        for c in ("test", "full")
    }
    assert all(shas == sample.shas[1:] for shas in commits.values())
    assert len(rows) == 9 * 2 * 4


def test_splits_by_line_kind_and_difficulty(sample: Sample) -> None:
    last = pick(score(sample), sha=sample.shas[4], policy="coverage", clock="test")
    assert {r["split"]: r["bugs"] for r in last} == {
        "all": 2, "new": 1, "modified": 1, "1-5 tests": 2,
    }  # fmt: skip


def test_difficulty_bands(sample: Sample) -> None:
    names = [f"tests.test_many::t{i}" for i in range(21)]
    for name in names:
        add_test(sample.rows[4], name, 0.1)
    add_bug(sample.rows[4], "m7", CORE, 7, "new", names[:6])
    add_bug(sample.rows[4], "m8", CORE, 7, "new", names)
    last = pick(score(sample), sha=sample.shas[4], policy="all", clock="test")
    bands = {r["split"]: r["bugs"] for r in last if r["split"].endswith("tests")}
    assert bands == {"1-5 tests": 2, "6-20 tests": 1, "21-100 tests": 1}


def row(repo: str, position: int, policy: str, value: float, bugs: int = 1) -> Row:
    names = [f"{m}_{b}" for m in ("catch", "missed") for b in (5, 10, 20, 30, 50)]
    return {
        "repo": repo, "sha": f"{repo}{position}", "position": position, "policy": policy,
        "clock": "test", "split": "all", "bugs": bugs,
        **dict.fromkeys([*names, "apfdc", "first"], value),
    }  # fmt: skip


def test_commits_and_repos_weigh_the_same() -> None:
    rows = [
        row("a", 0, "p", 1.0, bugs=9), row("a", 1, "p", 0.0), row("a", 2, "p", 0.5),
        row("b", 0, "p", 0.0),
    ]  # fmt: skip
    scores = {s["repo"]: s for s in summarize(rows)["scores"]}
    assert scores["a"]["catch_20"]["value"] == 0.5
    assert scores["overall"]["catch_20"]["value"] == 0.25  # not 1.5 / 4
    assert (scores["a"]["commits"], scores["overall"]["commits"]) == (3, 4)
    # The second view pools bugs: 9 of 12 score 1, one scores 0.5.
    assert scores["overall"]["by_bug"]["catch_20"] == pytest.approx(9.5 / 12)
    assert scores["a"]["catch_20"]["low"] <= 0.5 <= scores["a"]["catch_20"]["high"]


def test_differences_are_paired_by_commit() -> None:
    # The two policies move together, so their difference is certain although each varies.
    rows = [row("a", i, "p", (i % 7) / 10 + 0.2) for i in range(60)]
    rows += [row("a", i, "q", (i % 7) / 10) for i in range(60)]
    found = [d for d in summarize(rows)["differences"] if d["repo"] == "a"]
    assert {d["block"] for d in found} == {10, 20, 40}
    for d in found:
        assert (d["a"], d["b"]) == ("p", "q")
        assert (d["value"], d["low"], d["high"]) == pytest.approx((0.2, 0.2, 0.2))


def test_rows_out_of_order_give_the_same_summary() -> None:
    rows = [row("a", i, "p", (i % 7) / 10) for i in range(60)]
    assert summarize(rows) == summarize(rows[::-1])


def test_backtest_writes_the_same_files_twice(sample: Sample, tmp_path: Path) -> None:
    dataset = sample.write()
    for out in ("one", "two"):
        backtest(dataset, [(sample.cfg, sample.clone)], tmp_path / out)
    first = (tmp_path / "one" / "results.json").read_bytes()
    assert first == (tmp_path / "two" / "results.json").read_bytes()
    results = json.loads(first)
    assert results["dataset"]["label_version"] == 3
    assert results["repos"] == {"pkg": {"commits": 4, "bugs": 5}}
    assert pq.read_table(tmp_path / "one" / "scores.parquet").num_rows > 0  # pyright: ignore[reportUnknownMemberType]


def test_backtest_command(sample: Sample, tmp_path: Path) -> None:
    cfg = tmp_path / "pkg.toml"
    cfg.write_text(f'name = "pkg"\nurl = "{sample.clone.as_posix()}"\n')
    args = ["backtest", str(sample.write()), "--repo", str(cfg)]
    args += ["--out", str(tmp_path / "out"), "--work", str(tmp_path / "work"), "--part", "tuning"]
    done = CliRunner().invoke(app, args)
    assert done.exit_code == 0, done.output
    assert "| affected |" in done.output
    results = json.loads((tmp_path / "out" / "results.json").read_bytes())
    assert (results["part"], results["repos"]) == ("tuning", {"pkg": {"commits": 1, "bugs": 1}})


def test_backtest_command_says_which_repo_is_missing(sample: Sample, tmp_path: Path) -> None:
    cfg = tmp_path / "x.toml"
    cfg.write_text(f'name = "x"\nurl = "{sample.clone.as_posix()}"\n')
    args = ["backtest", str(sample.write()), "--repo", str(cfg), "--work", str(tmp_path / "work")]
    done = CliRunner().invoke(app, args)
    assert done.exit_code == 1
    assert "x: no caught bugs in the dataset" in done.output


@pytest.mark.parametrize("name", ["x.toml", "../pkg", "sub/x.toml"])
def test_repo_names_in_a_dataset_are_never_used_as_paths(sample: Sample, name: str) -> None:
    dataset = sample.write()
    (dataset / "manifest.json").write_text(json.dumps({"repos": {name: {}}}))
    done = CliRunner().invoke(app, ["backtest", str(dataset)])
    assert done.exit_code == 1
    assert "bad repo name in the dataset" in done.output


def test_a_repo_cannot_count_twice(sample: Sample) -> None:
    args = ["backtest", str(sample.write()), "--repo", "click", "--repo", "click"]
    done = CliRunner().invoke(app, args)
    assert done.exit_code == 1
    assert "listed twice" in done.output


def test_the_two_parts_make_up_the_whole(sample: Sample) -> None:
    def old(rows: list[Row]) -> list[Row]:
        return [r for r in rows if r["policy"] not in CANDIDATES]

    tuning, held_out = score(sample, "tuning"), score(sample, "held-out")
    assert {r["sha"] for r in tuning} == {sample.shas[1]}
    assert old(tuning) + held_out == score(sample)


def test_candidates_are_scored_on_the_tuning_commits_only(sample: Sample) -> None:
    assert pick(score(sample, "tuning"), policy="affected")
    for part in ("held-out", "all"):
        assert not pick(score(sample, part), policy="affected")


def test_orders_from_outside_are_scored_with_the_candidates(sample: Sample) -> None:
    dataset = sample.write()
    best = {s: {"ranker": [SUB, ADD, MISC, OLD_TWICE]} for s in sample.shas[2:3]}
    rows = score_repo(dataset, sample.cfg, sample.clone, "held-out", best)
    [found] = pick(rows, policy="ranker", clock="test", split="all")
    assert (found["sha"], found["first"]) == (sample.shas[2], 0.5)
    assert len(pick(rows, policy="affected", clock="test", split="all")) == 3


def test_models_without_a_feature_group_are_not_compared() -> None:
    rows = [row("a", i, p, 0.5) for p in ("ranker", "ranker without time") for i in range(4)]
    found = summarize(rows)
    assert {s["policy"] for s in found["scores"]} == {"ranker", "ranker without time"}
    assert found["differences"] == []

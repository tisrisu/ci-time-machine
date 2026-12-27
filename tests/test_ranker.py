"""The ranker learns what is there to learn, and never from the commits it is tested on."""

import json
import random
from collections.abc import Callable
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np
import pytest
from sample_history import ADD, CORE, MISC, NEW, SUB, TWICE, Sample
from typer.testing import CliRunner

from ctm import ranker
from ctm.cli import app
from ctm.features import DEPLOYABLE, GROUPS
from ctm.ranker import (
    ABLATIONS,
    GRID,
    Frame,
    Settings,
    frames,
    held_out_orders,
    order,
    train,
    tune,
)
from ctm.replay import Bug, Truth

REPOS = ("a", "b", "c", "d")
PLAIN = Settings("share", "score", 30, 7)
COLUMNS = [name for group in GROUPS.values() for name in group]
History = dict[str, list[Frame]]


def with_bugs(frame: Frame, catchers: list[str]) -> Frame:
    bugs = tuple(Bug("new", CORE, frozenset({t})) for t in catchers)
    return ranker.with_truth(frame, replace(frame.truth, bugs=bugs))


def made_up(commits: int = 20, size: int = 30) -> History:
    """Tests catch bugs exactly when they ran at least 5 changed lines."""
    rng = np.random.default_rng(1)
    history: History = {}
    for repo in REPOS:
        for i in range(commits):
            x = rng.uniform(0, 1, (size, len(COLUMNS))).astype(np.float32)
            lines = rng.integers(0, 7, size)
            x[:, COLUMNS.index("lines")] = lines
            tests = tuple(f"t::{n:02}" for n in range(size))
            seconds = dict.fromkeys(tests, 1.0)
            blank = Frame(
                repo, f"{repo}{i}", i < commits * 0.3, tests, np.ones(size), x,
                np.zeros(size), np.zeros(size), np.ones(size, bool), Truth(seconds, 0.0, (), {}),
            )  # fmt: skip
            hits = [t for t, n in zip(tests, lines, strict=True) if n >= 5]
            history.setdefault(repo, []).append(with_bugs(blank, hits))
    return history


@pytest.fixture(scope="module")
def history() -> History:
    return made_up()


@pytest.fixture
def small_grid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ranker, "GRID", (PLAIN, replace(PLAIN, leaves=31)))


def scrambled(history: History, which: Callable[[str, int, Frame], bool]) -> History:
    """The same history with nonsense for the answers of some commits."""
    rng = random.Random(0)
    return {
        repo: [
            with_bugs(f, rng.sample(f.tests, 5)) if which(repo, i, f) else f
            for i, f in enumerate(own)
        ]
        for repo, own in history.items()
    }


def test_a_planted_pattern_is_learned_and_noise_is_not(history: History) -> None:
    others = [f for r in "abc" for f in history[r]]
    target = history["d"][-1]
    hits = {t for bug in target.truth.bugs for t in bug.catchers}
    assert set(order(train(others, PLAIN), target, PLAIN)[: len(hits)]) == hits
    noise = scrambled(history, lambda r, i, f: True)
    model = train([f for r in "abc" for f in noise[r]], PLAIN)
    assert set(order(model, target, PLAIN)[: len(hits)]) != hits


def test_the_same_data_gives_the_same_model(history: History) -> None:
    assert train(history["a"], PLAIN).model_to_string() == (
        train(history["a"], PLAIN).model_to_string()
    )


def test_orders_hold_every_test_and_put_new_ones_first(history: History) -> None:
    known = np.ones(30)
    known[7] = np.nan
    target = replace(history["d"][-1], seconds=known)
    found = order(train(history["a"], PLAIN), target, PLAIN)
    assert found[0] == target.tests[7]
    assert sorted(found) == sorted(target.tests)


def test_score_per_second_prefers_the_quicker_of_two_equals(history: History) -> None:
    target = history["d"][-1]
    x = np.repeat(target.x[:1], 30, axis=0)
    target = replace(target, x=x, seconds=np.arange(30, 0, -1.0))
    found = order(train(history["a"], PLAIN), target, replace(PLAIN, sort="per second"))
    assert found == list(target.tests)[::-1]


def test_a_left_out_group_has_no_say(history: History) -> None:
    target = history["d"][-1]
    x = target.x.copy()
    x[:, COLUMNS.index("lines")] = 0
    groups = tuple(g for g in DEPLOYABLE if g != "coverage")
    model = train(history["a"], PLAIN, groups)
    assert order(model, target, PLAIN, groups) == order(model, replace(target, x=x), PLAIN, groups)


def test_the_grid_is_small_and_has_no_doubles() -> None:
    assert len(set(GRID)) == len(GRID) <= 20


# Which commits may teach the model that is tested on repo "d"


CHOSEN: dict[str, Settings] = dict.fromkeys(REPOS, PLAIN)


def orders_of(history: History, repo: str, name: str) -> dict[str, list[str]]:
    found = held_out_orders(history, CHOSEN)
    return {f.sha: found[f.sha][name] for f in history[repo] if not f.tuning}


def test_only_held_out_commits_are_ordered(history: History) -> None:
    found = held_out_orders(history, CHOSEN)
    assert set(found) == {f.sha for own in history.values() for f in own if not f.tuning}
    names = {"ranker", "ranker-own", "ranker-own-history", *ABLATIONS}
    assert all(set(by_name) == names for by_name in found.values())


def test_the_ranker_learns_nothing_from_the_repo_it_is_tested_on(history: History) -> None:
    clean = orders_of(history, "d", "ranker")
    assert orders_of(scrambled(history, lambda r, i, f: r == "d"), "d", "ranker") == clean
    # And the check can fail: the other repos do matter.
    assert orders_of(scrambled(history, lambda r, i, f: r == "a"), "d", "ranker") != clean


@pytest.mark.parametrize("name", ["ranker-own", "ranker-own-history"])
def test_walk_forward_learns_from_earlier_commits_only(name: str) -> None:
    history = made_up(commits=40)  # 12 to tune on, blocks start at 12 and 32
    clean = orders_of(history, "d", name)
    late = orders_of(scrambled(history, lambda r, i, f: i >= 12), "d", name)
    first_block = {f"d{i}" for i in range(12, 32)}
    assert {s: o for s, o in late.items() if s in first_block} == {
        s: o for s, o in clean.items() if s in first_block
    }
    assert late["d35"] != clean["d35"]
    early = orders_of(scrambled(history, lambda r, i, f: i < 12), "d", name)
    assert early["d12"] != clean["d12"]


@pytest.mark.usefixtures("small_grid")
def test_tuning_sees_neither_the_held_out_commits_nor_the_tested_repo(history: History) -> None:
    clean = tune(history)
    assert tune(scrambled(history, lambda r, i, f: not f.tuning)) == clean
    noisy = tune(scrambled(history, lambda r, i, f: r == "d"))
    assert noisy["repos"]["d"] == clean["repos"]["d"]
    assert noisy["repos"]["a"] != clean["repos"]["a"]


# Frames from a real replay


def test_frames_hold_the_answers_as_two_kinds_of_share(sample: Sample) -> None:
    last = frames(sample.write(), sample.cfg, sample.clone)[-1]
    # Two bugs: ADD and TWICE catch the first, NEW alone the second.
    share = dict(zip(last.tests, last.share, strict=True))
    hard = dict(zip(last.tests, last.hard, strict=True))
    assert share == {ADD: 0.5, SUB: 0, MISC: 0, NEW: 0.5, TWICE: 0.5}
    assert hard == {ADD: 0.25, SUB: 0, MISC: 0, NEW: 0.5, TWICE: 0.25}
    assert last.x.shape == (5, len(COLUMNS))


def test_tests_that_were_never_run_do_not_count_as_misses(sample: Sample) -> None:
    dataset = sample.write()
    # Only SUB, in test_core.py, ran the line that the first scored commit changed.
    everything = frames(dataset, sample.cfg, sample.clone)[0]
    assert everything.usable.all()
    by_coverage = replace(sample.cfg, select_by_coverage=True)
    limited = frames(dataset, by_coverage, sample.clone)[0]
    kept = {t for t, ok in zip(limited.tests, limited.usable, strict=True) if ok}
    assert kept == {t for t in limited.tests if t.startswith("tests.test_core")}


def test_frames_can_stop_after_the_tuning_commits(sample: Sample) -> None:
    dataset = sample.write()
    whole = frames(dataset, sample.cfg, sample.clone)
    first = frames(dataset, sample.cfg, sample.clone, tuning_only=True)
    assert [f.tuning for f in whole] == [True, False, False, False]
    assert [f.sha for f in first] == [whole[0].sha]


def test_tune_and_backtest_commands(
    sample: Sample, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, history: History
) -> None:
    configs: list[str] = []
    for repo in REPOS:
        cfg = tmp_path / f"{repo}.toml"
        cfg.write_text(f'name = "{repo}"\nurl = "{sample.clone.as_posix()}"\n')
        configs += ["--repo", str(cfg)]
    dataset = sample.write()

    def fake(_: object, cfg: object, __: object, tuning_only: bool = False) -> list[Frame]:
        own = history[getattr(cfg, "name")]  # noqa: B009
        return [f for f in own if f.tuning or not tuning_only]

    monkeypatch.setattr(ranker, "frames", fake)
    monkeypatch.setattr(ranker, "GRID", (PLAIN,))
    out = tmp_path / "ranker.json"
    work = ["--work", str(tmp_path / "work")]
    done = CliRunner().invoke(app, ["tune", str(dataset), *configs, "--out", str(out), *work])
    assert done.exit_code == 0, done.output
    assert ranker.read_settings(out) == CHOSEN
    chosen = json.loads(out.read_text("utf-8"))
    assert chosen["dataset"]["label_version"] == 3

    args = ["backtest", str(dataset), "--ranker", str(out), *work]
    done = CliRunner().invoke(app, args)
    assert done.exit_code != 0 and "held-out" in done.output


def test_settings_from_outside_the_grid_are_refused(tmp_path: Path) -> None:
    file = tmp_path / "ranker.json"
    chosen = {"target": "share", "sort": "score", "truncation": 30, "leaves": "7 machines=x"}
    file.write_text(json.dumps({"repos": {"a": {"chosen": chosen}}}))
    with pytest.raises(ValueError, match="not in the grid"):
        ranker.read_settings(file)


def test_backtest_scores_the_ranker(
    sample: Sample, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset = sample.write()
    name = sample.cfg.name
    cfg = tmp_path / "pkg.toml"
    cfg.write_text(
        f'name = "{name}"\nurl = "{sample.clone.as_posix()}"\n'
        f"source_dirs = {json.dumps(sample.cfg.source_dirs)}\n"
    )
    settings = tmp_path / "ranker.json"
    settings.write_text(json.dumps({"repos": {name: {"chosen": asdict(PLAIN)}}}))
    seen: list[object] = []

    def fake(history: History, chosen: dict[str, Settings]) -> dict[str, dict[str, list[str]]]:
        seen.append(chosen)
        return {f.sha: {"ranker": list(f.tests)} for own in history.values() for f in own}

    monkeypatch.setattr(ranker, "held_out_orders", fake)
    out = tmp_path / "out"
    args = ["backtest", str(dataset), "--repo", str(cfg), "--part", "held-out"]
    args += ["--ranker", str(settings), "--out", str(out), "--work", str(tmp_path / "work")]
    done = CliRunner().invoke(app, args)
    assert done.exit_code == 0, done.output
    assert seen == [{name: PLAIN}]
    results = json.loads((out / "results.json").read_text("utf-8"))
    assert {"ranker", "affected", "coverage"} <= {s["policy"] for s in results["scores"]}

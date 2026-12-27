"""A learned order: LightGBM's LambdaRank on the features of each (commit, test) pair.

The model that counts is tested on one repo and trained on the others, because a user's repo
has no planted bugs to learn from. Settings are picked on the first commits of the repos it is
trained on. Models that learn from the tested repo's own earlier commits are for comparison.
"""

import itertools
import json
import random
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Literal

import lightgbm as lgb
import numpy as np
from numpy.typing import NDArray

from ctm.config import RepoConfig
from ctm.features import DEPLOYABLE, GROUPS, features
from ctm.metrics import commit_metrics, first_catches
from ctm.policies import touching
from ctm.replay import Step, Truth, replay

ROUNDS = 200
RETRAIN = 20  # commits between two trainings on a repo's own past
MISSES = 1000  # tests per commit that caught nothing, at most
GRADES = 10  # LambdaRank wants whole numbers as answers
FIXED: dict[str, Any] = {
    "objective": "lambdarank",
    "learning_rate": 0.05,
    "min_data_in_leaf": 50,
    "label_gain": list(range(GRADES + 1)),
    "seed": 1,
    "deterministic": True,
    "force_row_wise": True,
    "verbose": -1,
}

Floats = NDArray[np.floating[Any]]


@dataclass(frozen=True)
class Settings:
    target: Literal["share", "hard"]  # what a test's answer is, see `Frame`
    sort: Literal["score", "per second"]
    truncation: int  # how many of the first places the training looks at
    leaves: int


# Written down before any of them was tried.
GRID = tuple(
    Settings(target, sort, truncation, leaves)
    for target in ("share", "hard")
    for truncation in (30, 300)
    for leaves in (7, 31)
    for sort in ("score", "per second")
)


@dataclass(frozen=True)
class Frame:
    """One commit as the model sees it, one row per test, and its answers."""

    repo: str
    sha: str
    tuning: bool
    tests: tuple[str, ...]
    seconds: Floats  # on the previous commit; nan for new tests
    x: Floats
    share: Floats  # of the commit's bugs that the test caught
    hard: Floats  # the same, but a bug counts 1 / (number of tests that caught it)
    usable: NDArray[np.bool_]  # False if the bugs never ran against the test's file
    truth: Truth


def with_truth(frame: Frame, truth: Truth) -> Frame:
    """The frame with the answers that follow from these bugs."""
    row = {t: i for i, t in enumerate(frame.tests)}
    share, hard = np.zeros(len(row)), np.zeros(len(row))
    for bug in truth.bugs:
        caught = [row[t] for t in bug.catchers]
        share[caught] += 1 / len(truth.bugs)
        hard[caught] += 1 / len(truth.bugs) / len(caught)
    return replace(frame, share=share, hard=hard, truth=truth)


def _test_file(test: str) -> str:
    parts = test.partition("::")[0].split(".")
    while len(parts) > 1 and parts[-1][:1].isupper():  # drop class names
        parts.pop()
    return ".".join(parts)


def _frame(cfg: RepoConfig, step: Step) -> Frame:
    past, change, truth = step.past, step.change, step.truth
    tests = change.tests
    usable = np.ones(len(tests), bool)
    if cfg.select_by_coverage:
        ran = {_test_file(t) for t, n in touching(truth.coverage, change.lines).items() if n}
        ran |= {_test_file(t) for bug in truth.bugs for t in bug.catchers}
        usable = np.array([_test_file(t) in ran for t in tests], bool)
    blank = Frame(
        repo=cfg.name,
        sha=change.sha,
        tuning=step.tuning,
        tests=tests,
        seconds=np.array([past.seconds.get(t, np.nan) for t in tests]),
        x=np.array(list(features(past, change).values()), np.float32).T,
        share=np.empty(0),
        hard=np.empty(0),
        usable=usable,
        truth=truth,
    )
    return with_truth(blank, replace(truth, coverage={}))  # the coverage is large


def frames(dataset: Path, cfg: RepoConfig, clone: Path, tuning_only: bool = False) -> list[Frame]:
    steps: Iterable[Step] = replay(dataset, cfg, clone)
    if tuning_only:
        steps = itertools.takewhile(lambda s: s.tuning, steps)
    return [_frame(cfg, step) for step in steps]


def _columns(groups: Sequence[str]) -> list[int]:
    owners = [group for group, names in GROUPS.items() for _ in names]
    return [i for i, group in enumerate(owners) if group in groups]


def train(
    known: Sequence[Frame], settings: Settings, groups: Sequence[str] = DEPLOYABLE
) -> lgb.Booster:
    """Every catching test and a fixed sample of the others; every repo weighs the same."""
    commits: dict[str, int] = {}
    parts: list[tuple[Frame, NDArray[np.intp], Floats]] = []
    for frame in known:
        answer = frame.share if settings.target == "share" else frame.hard
        old = frame.usable & ~np.isnan(frame.seconds)  # new tests go first without a model
        caught = np.flatnonzero(old & (answer > 0))
        if not len(caught):
            continue
        missed = np.flatnonzero(old & (answer == 0)).tolist()
        picked = random.Random(frame.sha).sample(missed, min(MISSES, len(missed)))
        rows = np.sort(np.array([*caught.tolist(), *picked], np.intp))
        parts.append(
            (frame, rows, np.ceil(np.round(GRADES * answer[rows] / answer[rows].max(), 6)))
        )
        commits[frame.repo] = commits.get(frame.repo, 0) + 1
    x = np.concatenate([frame.x[rows] for frame, rows, _ in parts])[:, _columns(groups)]
    weights = [
        np.full(len(rows), len(parts) / len(commits) / commits[frame.repo])
        for frame, rows, _ in parts
    ]
    data = lgb.Dataset(
        x,
        label=np.concatenate([grades for *_, grades in parts]),
        group=[len(rows) for _, rows, _ in parts],
        weight=np.concatenate(weights),
    )
    tuned = {"lambdarank_truncation_level": settings.truncation, "num_leaves": settings.leaves}
    return lgb.train(FIXED | tuned, data, num_boost_round=ROUNDS)  # pyright: ignore[reportUnknownMemberType]


def order(
    model: lgb.Booster, frame: Frame, settings: Settings, groups: Sequence[str] = DEPLOYABLE
) -> list[str]:
    """New tests first, then best score first; equal scores by speed."""
    found = model.predict(frame.x[:, _columns(groups)])  # pyright: ignore[reportUnknownMemberType]
    scores = np.asarray(found, float)
    if settings.sort == "per second":
        scores = scores - np.log(frame.seconds)  # exp(score) / seconds, as a sort key
    new = [t for t, s in zip(frame.tests, frame.seconds, strict=True) if np.isnan(s)]
    old = [
        (-score, seconds, test)
        for score, seconds, test in zip(
            scores.tolist(), frame.seconds.tolist(), frame.tests, strict=True
        )
        if seconds == seconds  # not nan
    ]
    return new + [test for *_, test in sorted(old)]


def _score(model: lgb.Booster, own: Sequence[Frame], settings: Settings) -> tuple[float, float]:
    """Mean catch rate at 20% of test time, and APFD-c."""
    found = [
        commit_metrics(
            first_catches(order(model, f, settings), f.truth.seconds, f.truth.bugs),
            sum(f.truth.seconds.values()),
            0.0,
        )
        for f in own
    ]
    return sum(m["catch_20"] for m in found) / len(own), sum(m["apfdc"] for m in found) / len(own)


def tune(history: Mapping[str, Sequence[Frame]]) -> dict[str, Any]:
    """For each repo, the settings that do best on the first commits of the other repos.

    Each of those is scored with a model trained on the rest of them, so neither the repo
    itself nor any later commit has a say.
    """
    first = {repo: [f for f in own if f.tuning] for repo, own in history.items()}
    models: dict[tuple[tuple[str, ...], Settings], lgb.Booster] = {}
    scores: dict[tuple[str, tuple[str, ...], Settings], tuple[float, float]] = {}

    def score(repo: str, teachers: tuple[str, ...], settings: Settings) -> tuple[float, float]:
        if (repo, teachers, settings) not in scores:
            key = teachers, replace(settings, sort="score")  # sorting happens after training
            if key not in models:
                models[key] = train([f for r in teachers for f in first[r]], settings)
            scores[repo, teachers, settings] = _score(models[key], first[repo], settings)
        return scores[repo, teachers, settings]

    out: dict[str, Any] = {}
    for tested in first:
        others = [r for r in first if r != tested]
        tried: list[dict[str, Any]] = []
        for settings in GRID:
            each = [score(r, tuple(o for o in others if o != r), settings) for r in others]
            catch, apfdc = (round(sum(values) / len(each), 6) for values in zip(*each, strict=True))
            tried.append({**asdict(settings), "catch_20": catch, "apfdc": apfdc})
        best = max(tried, key=lambda t: (t["catch_20"], t["apfdc"]))  # the first, if equal
        out[tested] = {"chosen": {k: best[k] for k in asdict(GRID[0])}, "tried": tried}
    return {"repos": out}


def read_settings(file: Path) -> dict[str, Settings]:
    repos = json.loads(file.read_text("utf-8"))["repos"]
    chosen = {repo: Settings(**found["chosen"]) for repo, found in repos.items()}
    if any(settings not in GRID for settings in chosen.values()):  # they go into LightGBM's options
        raise ValueError(f"{file}: settings that are not in the grid")
    return chosen


ABLATIONS = {
    f"ranker without {group}": tuple(g for g in DEPLOYABLE if g != group) for group in DEPLOYABLE
}


def held_out_orders(
    history: Mapping[str, Sequence[Frame]], chosen: Mapping[str, Settings]
) -> dict[str, dict[str, list[str]]]:
    """{commit: {model: its order}} for every commit that was not used for tuning."""
    out: dict[str, dict[str, list[str]]] = {}
    for repo, own in history.items():
        settings = chosen[repo]
        others = [f for r, theirs in history.items() if r != repo for f in theirs]
        held_out = [f for f in own if not f.tuning]
        for name, groups in {"ranker": DEPLOYABLE, **ABLATIONS}.items():
            model = train(others, settings, groups)
            for f in held_out:
                out.setdefault(f.sha, {})[name] = order(model, f, settings, groups)
        for name, groups in {"ranker-own": DEPLOYABLE, "ranker-own-history": tuple(GROUPS)}.items():
            for start in range(len(own) - len(held_out), len(own), RETRAIN):
                model = train(own[:start], settings, groups)
                for f in own[start : start + RETRAIN]:
                    out[f.sha][name] = order(model, f, settings, groups)
    return out

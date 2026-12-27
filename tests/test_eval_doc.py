"""The numbers in docs/eval.md come from the results files next to it."""

import json
import re
from pathlib import Path

import pytest
from eval_charts import ranker_tables, read, scores_by_key, tables

DOCS = Path(__file__).parents[1] / "docs"
RESULTS, TESTMON = read(DOCS / "eval-data")
RANKER = json.loads((DOCS / "eval-data" / "ranker.json").read_text("utf-8"))
TEXT = (DOCS / "eval.md").read_text("utf-8")


@pytest.mark.parametrize("name", ["overall", "repos", "gaps", "budgets", "splits", "testmon"])
def test_every_table_is_in_the_text(name: str) -> None:
    assert tables(RESULTS, TESTMON)[name] in TEXT


def test_the_numbers_in_the_short_answer() -> None:
    scores = scores_by_key(RESULTS)

    def share(policy: str, split: str = "all") -> str:
        return f"{scores['overall', policy, 'test', split]['catch_20']['value']:.1%}"

    short = TEXT[TEXT.index("## The short answer") : TEXT.index("## Results")]
    m = scores["overall", "coverage", "test", "all"]["catch_20"]
    assert f"{share('coverage')} of a commit's bugs" in short
    assert f"95% interval {100 * m['low']:.1f} to {m['high']:.1%}" in short
    for expected in (share("all"), share("random"), share("coverage-oracle")):
        assert expected in short
    assert (
        f"finds {share('coverage', 'new')} and the oracle {share('coverage-oracle', 'new')}"
        in short
    )


def test_pictures_and_links_exist() -> None:
    for target in re.findall(r"\]\(([^)#]+)", TEXT):
        assert target.startswith("http") or (DOCS / target).exists(), target


@pytest.mark.parametrize("name", ["candidates", "held-out", "without"])
def test_every_ranker_table_is_in_the_text(name: str) -> None:
    assert ranker_tables(RANKER)[name] in TEXT


def test_the_decision_follows_from_the_data() -> None:
    assert RANKER["part"] == "held-out"
    assert RANKER["dataset"] == RESULTS["dataset"]
    clearly_better = [
        d["b"]
        for d in RANKER["differences"]
        if (d["a"], d["repo"], d["clock"], d["metric"], d["block"])
        == ("coverage", "overall", "test", "catch_20", 20)
        and d["b"] in ("affected", "ranker")
        and d["high"] < 0  # the difference is `coverage` minus the other
    ]
    assert clearly_better == []
    assert "**`coverage` stays the default.**" in TEXT


def test_the_ranker_was_scored_with_the_frozen_settings_on_the_same_commits() -> None:
    old, new = scores_by_key(RESULTS), scores_by_key(RANKER)
    frozen = json.loads((DOCS.parent / "config" / "ranker.json").read_text("utf-8"))
    assert frozen["dataset"] == RANKER["dataset"]
    for repo, counts in RANKER["repos"].items():
        whole = old[repo, "coverage", "test", "all"]["commits"]
        assert counts["commits"] == whole - int(whole * 0.3)
        assert new[repo, "coverage", "test", "all"]["commits"] == counts["commits"]

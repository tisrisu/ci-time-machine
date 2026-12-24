"""The numbers in docs/eval.md come from the results files next to it."""

import re
from pathlib import Path

import pytest
from eval_charts import read, scores_by_key, tables

DOCS = Path(__file__).parents[1] / "docs"
RESULTS, TESTMON = read(DOCS / "eval-data")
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

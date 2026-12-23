from collections.abc import Mapping

import pytest

from ctm.policies import (
    HALF_LIFE,
    POLICIES,
    coverage,
    coverage_oracle,
    fastest_first,
    history,
    import_graph,
    name_match,
    random_order,
    suite_order,
)
from ctm.replay import Catch, Change, Lines, Past

A, B, C, D = "tests.test_a::t", "tests.test_b::t", "tests.test_c::t", "tests.test_d::t"
CORE = "src/pkg/core.py"


def past(
    seconds: Mapping[str, float] | None = None,
    coverage: Lines | None = None,
    catches: tuple[Catch, ...] = (),
) -> Past:
    return Past(seconds or dict.fromkeys((A, B, C, D), 1.0), coverage or {}, catches)


def change(
    tests: tuple[str, ...] = (A, B, C, D),
    lines: dict[str, set[int]] | None = None,
    imports: dict[str, int] | None = None,
    position: int = 100,
) -> Change:
    return Change("sha", position, tests, lines or {CORE: {5, 6}}, lambda: imports or {})


def test_suite_order_keeps_the_order() -> None:
    assert suite_order(past(), change()) == [A, B, C, D]


def test_random_order_depends_on_the_commit_only() -> None:
    tests = tuple(f"t::{i}" for i in range(30))
    first = random_order(past(), change(tests))
    assert first == random_order(Past({}, {}, ()), change(tests))
    assert first != list(tests) and sorted(first) == sorted(tests)


def test_fastest_first_uses_the_previous_times() -> None:
    known = past({A: 3.0, B: 1.0, C: 2.0, D: 0.5})
    assert fastest_first(known, change()) == [D, B, C, A]


def test_coverage_puts_most_touched_lines_first() -> None:
    ran = {C: {CORE: {5, 6}}, B: {CORE: {6, 90}}, A: {CORE: {90}}}
    assert coverage(past(coverage=ran), change()) == [C, B, A, D]


def test_equal_scores_run_the_quicker_test_first() -> None:
    ran = {B: {CORE: {5}}, C: {CORE: {5}}}
    known = past({A: 1.0, B: 2.0, C: 1.0, D: 1.0}, coverage=ran)
    assert coverage(known, change()) == [C, B, A, D]


def test_history_prefers_recent_catches_in_the_same_file() -> None:
    catches = (
        Catch(100 - 2 * HALF_LIFE, CORE, {B: 1.0}),  # counts a quarter
        Catch(100 - HALF_LIFE, CORE, {C: 1.0, D: 0.4}),  # half: 0.5 and 0.2
        Catch(99, "src/pkg/other.py", {A: 1.0}),
    )
    assert history(past(catches=catches), change()) == [C, B, D, A]


def test_history_adds_up_over_commits() -> None:
    catches = (Catch(98, CORE, {B: 0.5}), Catch(99, CORE, {B: 0.5, C: 0.6}))
    assert history(past(catches=catches), change())[:2] == [B, C]


def test_import_graph_orders_by_distance() -> None:
    order = import_graph(past(), change(imports={"tests.test_c": 1, "tests.test_b": 3}))
    assert order == [C, B, A, D]


def test_import_graph_finds_the_module_of_a_test_in_a_class() -> None:
    tests = (A, "tests.test_c.TestX::t")
    known = past(dict.fromkeys(tests, 1.0))
    assert import_graph(known, change(tests, imports={"tests.test_c": 1}))[0] == tests[1]


def test_name_match_prefers_the_test_file_then_the_name() -> None:
    tests = (
        "tests.test_a::test_plain",
        "tests.test_a::test_core_thing",  # the name mentions the module
        "tests.test_core::test_x",  # the module's own test file
        "tests.test_score::test_x",  # "core" is only part of a word
    )
    order = name_match(past(dict.fromkeys(tests, 1.0)), change(tests))
    assert order == [tests[2], tests[1], tests[0], tests[3]]


@pytest.mark.parametrize(
    ("file", "test"),
    [
        ("src/click/_termui_impl.py", "tests.test_termui_impl::t"),
        ("pkg/io/__init__.py", "t.test_io::t"),
    ],
)
def test_name_match_ignores_underscores_and_uses_the_package_name(file: str, test: str) -> None:
    tests = (A, test)
    assert name_match(past(dict.fromkeys(tests, 1.0)), change(tests, {file: {1}}))[0] == test


def test_name_match_prefers_the_nearer_folder() -> None:
    tests = ("nx.classes.tests.test_core::t", "nx.algorithms.tests.test_core::t")
    order = name_match(
        past(dict.fromkeys(tests, 1.0)), change(tests, {"nx/algorithms/core.py": {1}})
    )
    assert order == [tests[1], tests[0]]


def test_name_match_ignores_parameters() -> None:
    tests = (A, "tests.test_b::t[core]")
    assert name_match(past(dict.fromkeys(tests, 1.0)), change(tests)) == list(tests)


def test_new_tests_come_first_except_for_the_two_plain_orders() -> None:
    known = past({A: 1.0, B: 1.0, C: 1.0}, coverage={C: {CORE: {5}}})  # D is new
    for name, policy in POLICIES.items():
        order = policy(known, change())
        assert sorted(order) == [A, B, C, D], name
        assert (order[0] == D) == (name not in ("all", "random")), name


def test_oracle_uses_the_commits_own_coverage() -> None:
    known = past(coverage={A: {CORE: {5}}})
    assert coverage_oracle(known, change(), {B: {CORE: {5}}}) == [B, A, C, D]


def test_policy_names() -> None:
    assert list(POLICIES) == [
        "all",
        "random",
        "fastest-first",
        "name-match",
        "import-graph",
        "history",
        "coverage",
    ]

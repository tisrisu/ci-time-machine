import ast
import inspect
import json.decoder
import textwrap
import types

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ctm.mutate import Mutant, file_mutants

SRC = "def f(a, b):\n    if a < b and not a:\n        return a + 1\n    return True\n"


def assert_one_line_edit(original: str, mutant: Mutant) -> None:
    """Mutant parses, keeps the line count, and differs only on its own line."""
    ast.parse(mutant.source)
    before, after = original.splitlines(), mutant.source.splitlines()
    assert len(before) == len(after)
    changed = [i + 1 for i, (x, y) in enumerate(zip(before, after, strict=True)) if x != y]
    assert changed == [mutant.line]


def test_probe_selftest_kinds() -> None:
    kinds = sorted(m.operator for m in file_mutants(SRC, {2, 3}))
    assert kinds == ["binop", "boolop", "compare", "drop-not", "int-const", "return-none"]


def test_bool_constant() -> None:
    assert file_mutants(SRC, {4}) == [
        Mutant("return-none", 4, SRC.replace("return True", "return None")),
        Mutant("bool-const", 4, SRC.replace("return True", "return False")),
    ]


def by_operator(src: str, operator: str) -> list[str]:
    return [m.source for m in file_mutants(src, {1}) if m.operator == operator]


def test_return_none_skips_bare_and_none() -> None:
    assert by_operator("def f():\n    return\n", "return-none") == []
    assert file_mutants("def f():\n    return None\n", {2}) == []


def test_drop_call_statement() -> None:
    assert by_operator("log(x, y=1)\n", "drop-call") == ["pass\n"]
    assert by_operator("x = log(x)\n", "drop-call") == []  # value is used


def test_drop_last_positional_argument() -> None:
    assert by_operator("f(a, b, key=1)\n", "drop-arg") == ["f(a, key=1)\n"]
    assert by_operator("f(key=1)\n", "drop-arg") == []


def test_empty_string_constant() -> None:
    assert by_operator('sep = ""\n', "str-const") == ["sep = 'x'\n"]


def test_docstrings_and_strings_skipped() -> None:
    assert file_mutants('"""doc"""\nx = "s"\n', {1, 2}) == []


def test_only_requested_lines() -> None:
    assert {m.line for m in file_mutants(SRC, {3})} == {3}
    assert file_mutants(SRC, set()) == []


def test_syntax_error_gives_nothing() -> None:
    assert file_mutants("def (:\n", {1}) == []


def test_multiline_nodes_skipped() -> None:
    src = "x = (1 <\n     2)\n"
    assert all(m.operator == "int-const" for m in file_mutants(src, {1, 2}))


def test_drop_not_keeps_grouping() -> None:
    src = "y = x and not (a or b)\n"
    [m] = [m for m in file_mutants(src, {1}) if m.operator == "drop-not"]
    assert m.source == "y = x and (a or b)\n"


def test_non_ascii_columns() -> None:
    src = 'x = ("é" == y) + 1\n'
    sources = {m.source for m in file_mutants(src, {1})}
    assert sources == {
        "x = (('é' != y)) + 1\n",
        'x = ("é" == y) + 2\n',
        "x = (('é' == y) - 1)\n",
    }


def test_no_duplicates() -> None:
    sources = [m.source for m in file_mutants("a = 1 + 1 + 1\n", {1})]
    assert len(sources) == len(set(sources))


@pytest.mark.parametrize("module", [textwrap, json.decoder])
def test_real_modules_every_line(module: types.ModuleType) -> None:
    src = inspect.getsource(module)
    mutants = file_mutants(src, set(range(1, src.count("\n") + 2)))
    assert len(mutants) > 50
    for m in mutants:
        assert_one_line_edit(src, m)


_atom = st.sampled_from(["a", "b", "0", "1", "True", "False", "None", "xs"])
_expr = st.recursive(
    _atom,
    lambda inner: st.one_of(
        st.tuples(inner, st.sampled_from(["+", "-", "*", "//"]), inner).map(
            lambda t: f"({t[0]} {t[1]} {t[2]})"
        ),
        st.tuples(inner, st.sampled_from(["<", ">=", "==", "!=", "is", "in"]), inner).map(
            lambda t: f"({t[0]} {t[1]} {t[2]})"
        ),
        st.tuples(inner, st.sampled_from(["and", "or"]), inner).map(
            lambda t: f"({t[0]} {t[1]} {t[2]})"
        ),
        inner.map(lambda e: f"(not {e})"),
    ),
    max_leaves=8,
)


@given(_expr, _expr)
def test_generated_sources(e1: str, e2: str) -> None:
    src = f"def f(a, b, xs):\n    y = {e1}\n    return {e2}\n"
    for m in file_mutants(src, {2, 3}):
        assert_one_line_edit(src, m)

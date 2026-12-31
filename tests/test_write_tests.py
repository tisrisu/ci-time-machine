"""The prompt, the three tries, and the wall between the model's key and the model's code."""

import json
import re
import shutil
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
from test_build import make_repo
from typer.testing import CliRunner

from ctm import write_tests as module
from ctm.cli import app
from ctm.config import RepoConfig
from ctm.dataset import Row
from ctm.history import Commit, git
from ctm.judge import Room
from ctm.llm import BudgetSpent, Message, Model, Stopped
from ctm.write_tests import (
    MARK,
    MAX_FUNCTION,
    MAX_OUTPUT,
    ask_all,
    check_state,
    code_in,
    example,
    first_message,
    judge_all,
    retry_messages,
)

CFG = RepoConfig(name="tiny", url="u", source_dirs=("src",), import_root="src", timeout=60)
FILE = "src/tiny/__init__.py"
BUG = "0123456789abcdef"
MODEL = Model("maker/fake", "http://127.0.0.1:1/v1", None, "max_tokens", 100)
IMPORT = "from tiny import is_small\n\n\n"
GOOD = f"```python\n{IMPORT}def test_edge():\n    assert not is_small(100)\n```"
WRONG = f"```python\n{IMPORT}def test_edge():\n    assert is_small(100), 'a hundred'\n```"
BLIND = f"```python\n{IMPORT}def test_edge():\n    assert is_small(5)\n```"
OK = {"finish": "stop", "text": GOOD}


def bug(sha: str = "", **changes: object) -> Row:
    row: Row = {
        "sha": sha,
        "mutant_id": BUG,
        "file": FILE,
        "line": 6,
        "before": "    return n < 100",
        "after": "    return n < 101",
        "function": "is_small",
    }
    return {**row, **changes}


@pytest.fixture
def proj(tmp_path: Path) -> Path:
    make_repo(tmp_path / "proj")
    return tmp_path / "proj"


def write(tree: Path, file: str, source: str) -> str:
    (tree / file).parent.mkdir(parents=True, exist_ok=True)
    (tree / file).write_text(source, encoding="utf-8")
    return source


# The prompt


def test_the_model_sees_the_bug_and_what_it_needs(proj: Path) -> None:
    text = first_message(proj, CFG, bug())["content"]
    assert "module `tiny` of the Python package tiny" in text
    assert f"def is_small(n):\n    return n < 100{MARK}\n" in text
    assert "```python\nreturn n < 101\n```" in text
    # The test that names the function, with its import; not a shorter one.
    assert text.count("def test_") == 1
    assert "from tiny import add, is_small\n\n\ndef test_small():" in text


def test_the_control_is_not_told_the_bug(proj: Path) -> None:
    text = first_message(proj, CFG, bug(), control=True)["content"]
    assert "def is_small(n):\n    return n < 100\n" in text
    assert "HERE" not in text and "101" not in text


def test_a_method_comes_with_its_class_and_imports(proj: Path) -> None:
    source = write(
        proj,
        FILE,
        '"""Module."""\nimport os\nfrom re import (\n    sub,\n)\n\n\n'
        "class Box(dict):\n    '''Doc.'''\n\n    def __init__(self, n):\n        self.n = n\n\n"
        "    def other(self): pass\n\n    @property\n    def twice(self):\n"
        "        return self.n * 2\n",
    )
    line = source.splitlines().index("        return self.n * 2") + 1
    row = bug(line=line, before="        return self.n * 2", after="x", function="Box.twice")
    text = first_message(proj, CFG, row)["content"]
    assert "import os\nfrom re import (\n    sub,\n)\n" in text
    assert "class Box(dict):\n    def __init__(self, n):\n        self.n = n\n" in text
    assert f"    @property\n    def twice(self):\n        return self.n * 2{MARK}" in text
    assert "def other" not in text

    row = bug(line=12, before="        self.n = n", after="x", function="Box.__init__")
    assert first_message(proj, CFG, row)["content"].count("def __init__") == 1


def test_a_long_function_is_cut_around_the_bug(proj: Path) -> None:
    body = [f"    step_{i} = {'n' * 40}" for i in range(400)]
    source = write(proj, FILE, "\n".join(["def long(n):", '    """Explained."""', *body]) + "\n")
    row = bug(line=203, before=body[200], after="    pass", function="long")
    text = first_message(proj, CFG, row)["content"]
    code = text.split("```python\n")[1].split("```")[0]
    assert len(code) < MAX_FUNCTION + 100 < len(source)
    assert code.startswith("def long(n):\n    # [...]\n") and code.endswith("    # [...]\n")
    assert "Explained" not in code
    assert f"{body[199]}\n{body[200]}{MARK}\n{body[201]}\n" in code


def test_a_list_that_does_not_fit_the_code(proj: Path) -> None:
    with pytest.raises(ValueError, match="not the line in the list"):
        first_message(proj, CFG, bug(before="    return n < 7"))


def test_the_example_comes_from_the_nearest_tests(proj: Path) -> None:
    cfg = RepoConfig(name="tiny", url="u", source_dirs=("pkg",), test_dirs=("pkg",))
    long = "def test_long():\n" + "    x = 1\n" * 500
    write(proj, "pkg/a/tests/test_far.py", "def test_far():\n    x = 1\n    assert x\n")
    write(proj, "pkg/b/tests/test_code.py", f"{long}\ndef test_b():\n    x = 1\n    assert x\n")
    code, folder = example(proj, cfg, bug(file="pkg/b/code.py", function="_helper"))
    assert (code.split("(")[0], folder) == ("def test_b", "pkg/b/tests")
    # One that names the function wins over a near one.
    write(proj, "pkg/a/tests/test_far.py", "class TestA:\n    def test_far(self):\n        run()\n")
    code, folder = example(proj, cfg, bug(file="pkg/b/code.py", function="run"))
    assert (code, folder) == (
        "class TestA:\n    def test_far(self):\n        run()",
        "pkg/a/tests",
    )
    with pytest.raises(ValueError, match="no test to show"):
        example(proj, RepoConfig(name="tiny", url="u", test_dirs=("no",)), bug())


def test_what_the_model_hears_about_a_failed_try() -> None:
    first = {"role": "user", "content": "first"}
    output = "F\n=== FAILURES ===\nE   assert 3 == 4\n=== short test summary ===\nFAILED x"
    verdict = {"good": False, "reason": "fails on the real code", "output": output}
    asked = retry_messages(first, OK, verdict)
    assert [m["role"] for m in asked] == ["user", "assistant", "user"]
    assert asked[0] == first and asked[1]["content"] == GOOD
    assert (
        "That test fails on the real code. pytest says:\n\n```\nE   assert 3" in asked[2]["content"]
    )
    # That the test passed is all there is to know.
    quiet = retry_messages(first, OK, {**verdict, "reason": "passes with the bug"})
    assert quiet[2]["content"].startswith("That test passes with the bug.\n")
    cut = retry_messages(first, {"finish": "length", "text": ""}, {**verdict, "output": "y" * 5000})
    assert cut[1]["content"] == "(no answer)"  # servers refuse an empty message
    assert cut[2]["content"].startswith("Your answer was cut off")
    assert len(cut[2]["content"]) < MAX_OUTPUT + 300


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("```python\ndef test_a(): pass\n```", "def test_a(): pass\n"),
        ("Run:\n```bash\npytest\n```\nfor\n```py\ndef test_a(): 1\n```\n", "def test_a(): 1\n"),
        ("```python\ndef test_a(): pa", "def test_a(): pa"),  # cut off
        ("def test_a(): pass", "def test_a(): pass"),
        ("```\nx\n```", "x\n"),
        ("", ""),
    ],
)
def test_the_code_of_an_answer(text: str, code: str) -> None:
    assert code_in(text) == code


# The whole run, with a fake model and without the container


@pytest.fixture
def run(proj: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """`texts` are the model's answers in turn, `asked` the questions it got."""
    head = git(proj, "rev-parse", "HEAD").strip()
    texts: list[str | Exception] = []
    asked: list[list[Message]] = []

    def request(model: Model, messages: Sequence[Message]) -> dict[str, Any]:
        text = texts.pop(0)
        if isinstance(text, Exception):
            raise text
        asked.append(list(messages))
        return {"model": "f", "text": text, "finish": "stop", "tokens_in": 1, "tokens_out": 1}

    def ready(clone: Path, cfg: RepoConfig, commit: Commit, slot: Path) -> Room:
        shutil.copytree(proj, slot / "clean", ignore=shutil.ignore_patterns(".git"))
        return Room(cfg, Path(sys.executable), "src", slot, list)

    def clone(url: str, dest: Path) -> Path:
        return proj

    monkeypatch.setattr("ctm.llm._request", request)
    monkeypatch.setattr(module, "set_up", ready)
    monkeypatch.setattr(module, "sealed", lambda room: True)  # pyright: ignore[reportUnknownLambdaType, reportUnknownArgumentType]
    monkeypatch.setattr(module, "ensure_clone", clone)
    rows = [(CFG, bug(head))]
    state, said = tmp_path / "state", list[str]()

    def ask(control: bool = False) -> bool:
        check_state(state)
        return ask_all(MODEL, rows, state, tmp_path / "w", control, said.append)

    def judge() -> bool:
        check_state(state)
        shutil.rmtree(tmp_path / "w" / "judge", ignore_errors=True)
        return judge_all(rows, state, tmp_path / "w", said.append)

    return {
        "texts": texts, "asked": asked, "rows": rows, "state": state, "said": said,
        "ask": ask, "judge": judge,
    }  # fmt: skip


def test_three_tries(run: dict[str, Any]) -> None:
    run["texts"] += [WRONG, BLIND, GOOD]
    for _ in range(4):  # the fourth round has nothing left to do
        assert run["ask"]() and run["judge"]()
    first, second, third = run["asked"]
    assert len(first) == 1
    # The message of the assertion reaches the next question.
    assert "AssertionError: a hundred" in second[2]["content"]
    assert second[1]["content"] == WRONG
    # Only the last try is shown.
    assert third[1]["content"] == BLIND and "a hundred" not in str(third)
    assert "That test passes with the bug." in third[2]["content"]
    reasons = [line.split(": ")[1] for line in run["said"] if "tokens" not in line]
    assert reasons == ["fails on the real code", "passes with the bug", "good"]


def test_no_fourth_try_and_none_without_a_verdict(run: dict[str, Any]) -> None:
    run["texts"] += [BLIND] * 3
    assert run["ask"]() and run["ask"]()
    assert len(run["asked"]) == 1
    for _ in range(4):
        assert run["judge"]() and run["ask"]()
    assert len(run["asked"]) == 3


def test_the_control_gets_one_try(run: dict[str, Any]) -> None:
    run["texts"] += [GOOD, BLIND]
    for _ in range(2):
        assert run["ask"](control=True) and run["judge"]()
    assert ["HERE" in q[0]["content"] for q in run["asked"]] == [True, False]
    names = sorted(p.name[17] for p in (run["state"] / "verdicts").rglob("*.json"))
    assert names == ["0", "1"]


def test_the_daily_limit_is_not_a_failure(run: dict[str, Any]) -> None:
    run["texts"] += [BudgetSpent("95 requests")]
    assert run["ask"](control=True)
    assert run["said"] == ["stopped for today: 95 requests"]


def test_trouble_with_one_question_and_with_all(run: dict[str, Any]) -> None:
    run["texts"] += [Stopped("too long"), GOOD]
    assert not run["ask"](control=True)
    assert len(run["asked"]) == 1  # the next question was still asked
    run["rows"] *= 3
    run["texts"] += [Stopped("down")] * 2
    assert not run["ask"]()
    assert run["texts"] == []


def test_nothing_runs_in_an_open_container(
    run: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    run["texts"] += [GOOD]
    run["ask"]()
    monkeypatch.setattr(module, "sealed", lambda room: False)  # pyright: ignore[reportUnknownLambdaType, reportUnknownArgumentType]
    with pytest.raises(RuntimeError, match="network"):
        run["judge"]()
    assert not (run["state"] / "verdicts").exists()
    monkeypatch.setattr(module, "set_up", lambda *a: None)  # pyright: ignore[reportUnknownLambdaType, reportUnknownArgumentType]
    assert not run["judge"]()
    assert "could not be installed" in run["said"][-1]


@pytest.mark.parametrize(
    ("program", "expected"),
    [
        ("print('it runs'); raise OSError('Network is unreachable')", True),
        ("print('it runs')", False),
        ("print('Network is unreachable')", False),  # nothing started
    ],
)
def test_sealed(tmp_path: Path, program: str, expected: bool) -> None:
    def wrap(cmd: Sequence[str]) -> list[str]:
        return [cmd[0], "-c", program]

    assert module.sealed(Room(CFG, Path(sys.executable), None, tmp_path, wrap)) is expected


# The folder that goes from one job to the other

ANSWER: dict[str, object] = {
    "bug": BUG, "attempt": 1, "asked_at": "t", "model": "m", "text": "t", "finish": "stop",
    "tokens_in": 1, "tokens_out": 1, "messages": [],
}  # fmt: skip
VERDICT = {"good": True, "reason": "good", "output": ""}
NAME = f"{BUG}-1-{BUG}.json"


def test_a_good_folder(tmp_path: Path) -> None:
    check_state(tmp_path / "none yet")
    write(tmp_path, f"answers/maker_m-1.5/{NAME}", json.dumps(ANSWER))
    write(tmp_path, f"verdicts/maker_m-1.5/{NAME}", json.dumps(VERDICT))
    check_state(tmp_path)


@pytest.mark.parametrize(
    ("file", "content"),
    [
        (f"answers/m/{BUG}-4-{BUG}.json", json.dumps(ANSWER)),
        (f"answers/{NAME}", json.dumps(ANSWER)),
        (f"other/m/{NAME}", json.dumps(ANSWER)),
        ("answers/m/conftest.py", ""),
        (f"answers/m/{NAME}", json.dumps(VERDICT)),
        (f"answers/m/{NAME}", json.dumps({**ANSWER, "attempt": True})),
        (f"answers/m/{NAME}", json.dumps({**ANSWER, "text": "x" * 200_000})),
        (f"verdicts/m/{NAME}", json.dumps({**VERDICT, "good": "yes"})),
        (f"verdicts/m/{NAME}", json.dumps({**VERDICT, "more": 1})),
        (f"verdicts/m/{NAME}", "[]"),
        (f"verdicts/m/{NAME}", "no json"),
    ],
)
def test_a_bad_folder(tmp_path: Path, file: str, content: str) -> None:
    write(tmp_path, file, content)
    with pytest.raises(ValueError):
        check_state(tmp_path)


def test_too_many_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write(tmp_path, f"verdicts/m/{NAME}", json.dumps(VERDICT))
    monkeypatch.setattr(module, "MAX_FILES", 0)
    with pytest.raises(ValueError, match="1 files"):
        check_state(tmp_path)


# The commands and the workflow


def test_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, ...]] = []

    def fake(result: bool) -> Callable[..., bool]:
        def call(*args: Any) -> bool:
            calls.append(args)
            return result

        return call

    monkeypatch.setattr("ctm.cli.ask_all", fake(True))
    monkeypatch.setattr("ctm.cli.judge_all", fake(False))
    gaps, state = "docs/eval-data/gaps.json", str(tmp_path / "state")
    ask = ["write-tests", gaps, state, "--bugs", "practice", "--model"]
    assert CliRunner().invoke(app, [*ask, "hosted"]).exit_code == 0
    assert CliRunner().invoke(app, [*ask, "small"]).exit_code == 0
    assert CliRunner().invoke(app, ["judge-tests", gaps, state]).exit_code == 1
    hosted, small, judged = calls
    assert (hosted[0].key_name, hosted[4], small[0].key_name, small[4]) == (
        "GROQ_API_KEY",
        True,
        None,
        False,
    )
    assert (len(hosted[1]), len(judged[0])) == (12, 72)


def test_the_key_and_the_written_code_never_meet() -> None:
    text = Path(".github/workflows/write-tests-round.yml").read_text(encoding="utf-8")
    text = re.sub(r"^\s*#.*\n", "", text, flags=re.M)
    head, jobs = text.split("\njobs:\n")
    write_job, judge_job = jobs.split("\n  judge:\n")
    assert "secrets:" in head
    # One step gets the key, and only when the hosted model is asked.
    assert write_job.count("secrets.") == 1 and "judge-tests" not in write_job
    assert "judge-tests" in judge_job
    for word in ("secrets", "GROQ", "github.token", "GH_TOKEN", "env:"):
        assert word not in judge_job
    assert "persist-credentials: false" in write_job and "persist-credentials: false" in judge_job

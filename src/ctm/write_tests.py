"""Let a model write the tests that are missing, in up to three tries per bug.

Two halves that never run on the same machine: `ask_all` talks to the model and has its key,
`judge_all` runs what the model wrote and has none. They pass a folder back and forth:

    answers/<model>/<bug>-<try>-<hash>.json     from `ctm.llm`
    verdicts/<model>/<the same name>            good, reason, output

A question is worked out anew each time from the answers and verdicts before it, so a run can stop
anywhere and the next one goes on from there. Try 0 is the control: the model is not told the bug.
"""

import ast
import json
import re
import subprocess
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import asdict
from itertools import groupby
from pathlib import Path
from typing import Any, cast

from ctm.config import RepoConfig
from ctm.dataset import Row
from ctm.gaps import Function, find_function, first_line
from ctm.history import check_hash, ensure_clone, worktree
from ctm.judge import Room, judge, set_up
from ctm.llm import Answer, BudgetSpent, Message, Model, Stopped, ask, place
from ctm.screen import commit_by_sha

TRIES = 3
CONTROL = 0  # the number of the try in which the bug is not named
# In characters. The free plan takes 8,000 tokens a minute, and 3,000 are for the answer.
MAX_FUNCTION, MAX_CLASS, MAX_IMPORTS = 6000, 2500, 1500
MAX_EXAMPLE, MAX_LAST_TRY, MAX_OUTPUT = 1500, 2500, 1200
MARK = "  # <-- HERE"
GAP = "    # [...]"

PROMPT = """This is part of the module `{module}` of the Python package {repo}:

```python
{code}
```

{task}

Rules:
- Write one pytest test function and the imports it needs.
- Call the function above, or go through the public interface of the package.
- Test what the code does. Do not read its source or look at its signature.
- Do not use the network.
- Answer with one Python code block and nothing else. Do not explain, and do not write comments.

An existing test of this package, as an example of its style:

```python
{example}
```
"""

BUG = """Suppose somebody changed the line marked with `# <-- HERE` by mistake, from

```python
{before}
```

to

```python
{after}
```

All existing tests would still pass. Write the missing test. It must pass on the code above and \
fail after this change."""

NO_BUG = """Write a test for `{function}` that is missing so far. It must pass on the code above \
and fail if somebody breaks the function by mistake."""

RETRY = """{cut_off}That test {reason}.{output}

Write a better test, by the same rules."""

Echo = Callable[[str], None]


def _lines(source: str, first: int, last: int) -> str:
    return "\n".join(source.splitlines()[first - 1 : last])


def _shorten(text: str, limit: int) -> str:
    """The start and the end of a text."""
    if len(text) <= limit:
        return text
    return f"{text[: limit // 3]}\n[...]\n{text[-(limit - limit // 3) :]}"


def _function(source: str, node: Function, line: int, mark: bool) -> str:
    """The function, without its docstring or lines far from the bug if it is too long."""
    rows = source.splitlines()
    if mark:
        rows[line - 1] += MARK
    start, body = first_line(node), node.body[0]
    every = range(start, (node.end_lineno or node.lineno) + 1)
    keep = set(every)

    def size() -> int:
        return sum(len(rows[n - 1]) + 1 for n in keep)

    if size() > MAX_FUNCTION and ast.get_docstring(node) is not None:
        keep -= set(range(body.lineno, (body.end_lineno or body.lineno) + 1))
    if size() > MAX_FUNCTION:
        rest = sorted(keep, key=lambda n: (n >= body.lineno, abs(n - line)))
        keep = set[int]()
        for n in rest:  # the signature first, then outwards from the bug
            if size() + len(rows[n - 1]) >= MAX_FUNCTION:
                break
            keep.add(n)
    out: list[str] = []
    for n in every:
        if n in keep:
            out.append(rows[n - 1])
        elif out[-1:] != [GAP]:
            out.append(GAP)
    return "\n".join(out)


def _class(source: str, node: ast.ClassDef, method: Function) -> str:
    """The header of a class and its `__init__`, unless that is the method itself."""
    parts = [f"class {node.name}({', '.join(ast.unparse(b) for b in node.bases)}):"]
    for item in node.body:
        if isinstance(item, ast.FunctionDef) and item.name == "__init__" and item is not method:
            whole = _lines(source, first_line(item), item.end_lineno or item.lineno)
            if len(whole) > MAX_CLASS:
                last = max(item.lineno, item.body[0].lineno - 1)
                whole = _shorten(_lines(source, first_line(item), last), MAX_CLASS) + "\n" + GAP
            parts.append(whole)
    return "\n".join(parts)


def _imports(source: str, used: set[str] | None = None) -> str:
    """The imports at the top of a file; only those that bind a name in `used`, if given."""
    out: list[str] = []
    for node in ast.parse(source).body:
        if isinstance(node, ast.Import | ast.ImportFrom):
            names = {(a.asname or a.name).split(".")[0] for a in node.names}
            if used is None or names & used:
                out.append(_lines(source, node.lineno, node.end_lineno or node.lineno))
    return "\n".join(out)


def _test_functions(source: str) -> Iterator[tuple[str, Function]]:
    """Every test, with the header of its class if it has one."""
    for node in ast.parse(source).body:
        inside = isinstance(node, ast.ClassDef)
        for item in node.body if inside else [node]:
            if isinstance(item, ast.FunctionDef) and item.name.startswith("test"):
                yield f"class {node.name}:\n" if inside else "", item


def example(tree: Path, cfg: RepoConfig, row: Row) -> tuple[str, str]:
    """An existing test close to the function, and the folder it is in.

    A short one that names the function, or one from the nearest test file.
    """
    *classes, name = row["function"].split(".")
    if name.startswith("__") and classes:
        name = classes[-1]
    word = re.compile(rf"\b{re.escape(name)}\b")
    here = Path(row["file"])
    files: list[tuple[tuple[bool, int, bool, str], str]] = []
    for path in {p for d in cfg.test_dirs for p in (tree / d).rglob("test_*.py")}:
        source = path.read_bytes().decode("utf-8", "replace")
        there = path.relative_to(tree)
        shared = len(set(here.parents) & set(there.parents))
        other = here.stem.strip("_") not in there.stem
        files.append(((not word.search(source), -shared, other, there.as_posix()), source))
    for (*_, file), source in sorted(files):
        found: list[tuple[tuple[bool, bool, int, int], str, Function]] = []
        for header, node in _test_functions(source):
            first, last = first_line(node), node.end_lineno or node.lineno
            text = _lines(source, first, last)
            if len(text) <= MAX_EXAMPLE:
                key = (not word.search(text), last - first < 2, last - first, first)
                found.append((key, header + text, node))
        if found:
            _, text, node = min(found, key=lambda f: f[0])
            used = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
            code = f"{_imports(source, used)}\n\n\n{text}".strip()
            return code, Path(file).parent.as_posix()
    raise ValueError(f"{cfg.name} has no test to show")


def first_message(tree: Path, cfg: RepoConfig, row: Row, control: bool = False) -> Message:
    source = (tree / row["file"]).read_bytes().decode("utf-8", "replace")
    found = find_function(source, row["line"])
    if found is None or source.splitlines()[row["line"] - 1] != row["before"]:
        raise ValueError(f"{row['file']}:{row['line']} is not the line in the list")
    classes, node = found
    parts = [_shorten(_imports(source), MAX_IMPORTS), *(_class(source, c, node) for c in classes)]
    parts.append(_function(source, node, row["line"], mark=not control))
    module = Path(row["file"]).relative_to(cfg.import_root or ".").with_suffix("")
    if control:
        task = NO_BUG.format(function=row["function"])
    else:
        task = BUG.format(before=row["before"].strip(), after=row["after"].strip())
    text = PROMPT.format(
        module=".".join(p for p in module.parts if p != "__init__"),
        repo=cfg.name,
        code="\n\n".join(p for p in parts if p),
        task=task,
        example=example(tree, cfg, row)[0],
    )
    return {"role": "user", "content": text}


def retry_messages(first: Message, answer: Answer, verdict: Mapping[str, Any]) -> list[Message]:
    """The first question again, the last try and what was wrong with it.

    Only the last try, to stay within the tokens of a minute.
    """
    output = ""
    if verdict["reason"] != "passes with the bug" and verdict["output"]:
        # From the first failure on; the lines before are dots and a header.
        text = re.split(r"^=+ (?:FAILURES|ERRORS) =+\n", verdict["output"], flags=re.M)[-1]
        output = f" pytest says:\n\n```\n{_shorten(text.strip(), MAX_OUTPUT)}\n```"
    cut_off = "Your answer was cut off because it was too long. " * (answer["finish"] == "length")
    text = RETRY.format(cut_off=cut_off, reason=verdict["reason"], output=output)
    last = _shorten(answer["text"], MAX_LAST_TRY) or "(no answer)"
    return [first, {"role": "assistant", "content": last}, {"role": "user", "content": text}]


def code_in(text: str) -> str:
    """The code of an answer: the first block that holds a test, or all of it without blocks."""
    blocks = re.findall(r"^[ \t]*```[^\n]*\n(.*?)(?:^[ \t]*```|\Z)", text, flags=re.M | re.S)
    return next((b for b in blocks if "def test" in b), blocks[0] if blocks else text)


# The two halves do not trust each other's files.
_NAME = re.compile(r"(answers|verdicts)/[\w.-]+/[0-9a-f]{16}-[0-3]-[0-9a-f]{16}\.json")
_SHAPE: dict[str, dict[str, type]] = {
    "answers": {
        **dict.fromkeys(("bug", "asked_at", "model", "text", "finish"), str),
        **dict.fromkeys(("attempt", "tokens_in", "tokens_out"), int),
        "messages": list,
    },
    "verdicts": {"good": bool, "reason": str, "output": str},
}
MAX_FILE, MAX_FILES = 200_000, 5_000


def check_state(state: Path) -> None:
    """Refuse a folder that holds anything but answers and verdicts of the expected shape."""
    files = [p for p in state.rglob("*") if p.is_symlink() or not p.is_dir()]
    if len(files) > MAX_FILES:
        raise ValueError(f"{len(files)} files in {state}")
    for path in files:
        name = path.relative_to(state).as_posix()
        if path.is_symlink() or not _NAME.fullmatch(name) or path.stat().st_size > MAX_FILE:
            raise ValueError(f"unexpected file {name[:200]!r}")
        data: Any = json.loads(path.read_text(encoding="utf-8"))
        fields = cast(dict[str, object], data) if type(data) is dict else {}
        types = {k: type(v) for k, v in fields.items()}
        if types != _SHAPE[name.split("/")[0]]:
            raise ValueError(f"unexpected content in {name}")


def _verdict_file(state: Path, answer: Path) -> Path:
    return state / "verdicts" / answer.parent.name / answer.name


def next_try(
    model: Model, first: Message, bug: str, tries: Sequence[int], state: Path
) -> tuple[list[Message], int] | None:
    """What to ask next about a bug. None: it is done, or its last answer waits for a verdict."""
    messages = [first]
    for attempt in tries:
        path = place(model, messages, bug, attempt, state / "answers")
        if not path.exists():
            return messages, attempt
        verdict_file = _verdict_file(state, path)
        if not verdict_file.exists():
            return None
        verdict = json.loads(verdict_file.read_text(encoding="utf-8"))
        if verdict["good"]:
            return None
        answer = json.loads(path.read_text(encoding="utf-8"))
        messages = retry_messages(first, answer, verdict)
    return None


def ask_all(
    model: Model,
    rows: Iterable[tuple[RepoConfig, Row]],
    state: Path,
    work: Path,
    control: bool,
    echo: Echo,
) -> bool:
    """Ask for the next test for every bug that needs one. False if something went wrong."""
    failed = 0
    clones: dict[str, Path] = {}
    for cfg, row in rows:
        if cfg.name not in clones:
            clones[cfg.name] = ensure_clone(cfg.url, work / "clones" / cfg.name)
        tree = work / "ask" / cfg.name / "tree"
        worktree(clones[cfg.name], tree, check_hash(row["sha"]))
        kinds = [(False, range(1, TRIES + 1)), (True, range(CONTROL, CONTROL + 1))]
        for unnamed, tries in kinds if control else kinds[:1]:
            first = first_message(tree, cfg, row, unnamed)
            todo = next_try(model, first, row["mutant_id"], tries, state)
            if todo is None:
                continue
            messages, attempt = todo
            label = f"{cfg.name} {row['function']} {row['mutant_id']}-{attempt}"
            try:
                answer = ask(model, messages, row["mutant_id"], attempt, state / "answers")
            except BudgetSpent as stop:
                echo(f"stopped for today: {stop}")
                return not failed
            except Stopped as stop:
                echo(f"{label}: {stop}")
                failed += 1
                if failed == 2:  # so it is not about this one question
                    return False
                continue
            echo(f"{label}: {answer['tokens_in']} tokens in, {answer['tokens_out']} out")
    return not failed


CONNECT = "import socket; print('it runs'); socket.create_connection(('1.1.1.1', 443), 5)"


def sealed(room: Room) -> bool:
    """Whether a program in the container starts and cannot reach the network."""
    cmd = room.wrap([str(room.python), "-c", CONNECT])
    probe = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return "it runs" in probe.stdout and "Network is unreachable" in probe.stdout


def judge_all(rows: Iterable[tuple[RepoConfig, Row]], state: Path, work: Path, echo: Echo) -> bool:
    """Judge every answer that has no verdict. False if a commit could not be installed."""
    bugs = {row["mutant_id"]: (cfg, row) for cfg, row in rows}
    waiting = [
        (*bugs[path.name.split("-")[0]], path)
        for path in sorted((state / "answers").rglob("*.json"))
        if not _verdict_file(state, path).exists()
    ]

    def commit(item: tuple[RepoConfig, Row, Path]) -> tuple[str, str]:
        return item[0].name, item[1]["sha"]

    fine = True
    for (name, sha), group in groupby(sorted(waiting, key=commit), key=commit):
        tries = list(group)
        cfg = tries[0][0]
        clone = ensure_clone(cfg.url, work / "clones" / name)
        room = set_up(clone, cfg, commit_by_sha(clone, check_hash(sha)), work / "judge" / name)
        if room is None:
            echo(f"{name} {sha}: could not be installed")
            fine = False
            continue
        if not sealed(room):
            raise RuntimeError("the container does not run or can reach the network")
        for _, row, path in tries:
            answer = json.loads(path.read_text(encoding="utf-8"))
            _, folder = example(room.slot / "clean", cfg, row)
            verdict = judge(room, row, code_in(answer["text"]), folder)
            target = _verdict_file(state, path)
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = work / "verdict.json"  # half a file in `state` would stop every later run
            tmp.write_text(json.dumps(asdict(verdict), indent=1), encoding="utf-8", newline="\n")
            tmp.replace(target)
            echo(f"{path.parent.name} {name} {row['function']} {path.stem}: {verdict.reason}")
    return fine

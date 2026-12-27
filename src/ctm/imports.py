"""Which file imports which, read from the source without running it.

Imports inside functions and under `if TYPE_CHECKING` count too. Importing `a.b.c` also
runs the `__init__` files of `a` and `a.b`, so those are edges as well.
"""

import ast
import functools
import os
import subprocess
import warnings
from collections.abc import Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ctm.history import GitError, git
from ctm.identity import module_name

RawImport = tuple[int, str, tuple[str, ...]]  # dots in front, module, names after `import`


def parse(source: str) -> ast.Module:
    """The syntax tree of a file; an empty one if it does not parse."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # old code has invalid escapes and the like
            return ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return ast.Module([], [])


def raw_imports(source: str) -> tuple[RawImport, ...]:
    """The import statements of a file."""
    tree = parse(source)
    found: set[RawImport] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {(0, alias.name, ()) for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            found.add((node.level, node.module or "", tuple(a.name for a in node.names)))
    return tuple(sorted(found))


def _dotted(path: str, import_root: str) -> str:
    """`src/click/core.py` -> `click.core`; a package's `__init__.py` is the package."""
    if import_root != ".":
        path = path.removeprefix(import_root + "/")
    return module_name(path).removesuffix(".__init__")


def import_edges(files: Mapping[str, Sequence[RawImport]], import_root: str) -> dict[str, set[str]]:
    """{file: files of the same project it imports}."""
    by_name = {_dotted(path, import_root): path for path in files}
    edges: dict[str, set[str]] = {}
    for path, imports in files.items():
        name = _dotted(path, import_root)
        package = name if path.endswith("/__init__.py") else name.rpartition(".")[0]
        out: set[str] = set()
        for level, module, names in imports:
            if level:
                parts = package.split(".") if package else []
                if level - 1 >= len(parts):
                    continue  # more dots than folders
                base = ".".join(parts[: len(parts) - level + 1])
                module = f"{base}.{module}" if module else base
            targets = [module, *(f"{module}.{n}" for n in names)]
            pieces = module.split(".")
            targets += [".".join(pieces[:i]) for i in range(1, len(pieces))]
            out |= {by_name[t] for t in targets if t in by_name}
        edges[path] = out - {path}
    return edges


def distances(edges: Mapping[str, Iterable[str]], changed: Iterable[str]) -> dict[str, int]:
    """Fewest import steps from each file to a changed one; unconnected files are left out."""
    importers: dict[str, list[str]] = {}
    for path, targets in edges.items():
        for target in targets:
            importers.setdefault(target, []).append(path)
    level = list(changed)
    found = dict.fromkeys(level, 0)
    step = 0
    while level:
        step += 1
        reached = [p for target in level for p in importers.get(target, ())]
        level = [p for p in dict.fromkeys(reached) if p not in found]
        found.update(dict.fromkeys(level, step))
    return found


def _git_input(clone: Path, lines: Iterable[str], *args: str, lazy: bool = True) -> bytes:
    env = os.environ if lazy else {**os.environ, "GIT_NO_LAZY_FETCH": "1"}
    text = "".join(f"{line}\n" for line in lines).encode()
    return subprocess.run(
        ["git", *args], cwd=clone, input=text, capture_output=True, check=True, env=env
    ).stdout


def read_files(clone: Path, names: Sequence[str]) -> Iterator[str]:
    """The contents behind git object names such as an id or `<commit>:<path>`."""
    data = _git_input(clone, names, "cat-file", "--batch")
    start = 0
    for name in names:
        end = data.index(b"\n", start)
        header = data[start:end].split()
        if header[-1] == b"missing":
            raise GitError(f"no contents for {name} in {clone}")
        size = int(header[2])
        yield data[end + 1 : end + 1 + size].decode("utf-8", "replace")
        start = end + 1 + size + 1


class ImportReader:
    """Imports of every Python file at a commit. Each version of a file is parsed once."""

    def __init__(self, clone: Path, folders: Sequence[str]) -> None:
        self.clone = clone
        self.folders = sorted(set(folders))
        self.parsed: dict[str, tuple[RawImport, ...]] = {}

    def fetch(self, shas: Sequence[str]) -> None:
        """Get the contents these commits need that a clone made with a filter still lacks.

        git would fetch them too, but one by one, whenever it finds one missing.
        """
        with ThreadPoolExecutor(8) as pool:
            blobs = {blob for found in pool.map(self._blobs, shas) for blob in found.values()}
        listed = _git_input(self.clone, blobs, "cat-file", "--batch-check", lazy=False)
        missing = [x.split()[0] for x in listed.decode().splitlines() if x.endswith(" missing")]
        if missing:
            args = ("fetch", "-q", "--no-tags", "--no-write-fetch-head", "--filter=blob:none")
            _git_input(self.clone, missing, *args, "origin", "--stdin")

    def at(self, sha: str) -> dict[str, tuple[RawImport, ...]]:
        blobs = self._blobs(sha)
        self._parse(sorted(set(blobs.values()) - self.parsed.keys()))
        return {path: self.parsed[blob] for path, blob in blobs.items()}

    @functools.cache  # noqa: B019 - a reader lives as long as one replay
    def _blobs(self, sha: str) -> dict[str, str]:
        """{path: id of its contents} for every Python file."""
        blobs: dict[str, str] = {}
        for entry in git(self.clone, "ls-tree", "-r", "-z", sha, "--", *self.folders).split("\0"):
            head, _, path = entry.partition("\t")
            if path.endswith(".py"):
                blobs[path] = head.split()[2]
        return blobs

    def _parse(self, blobs: Sequence[str]) -> None:
        if not blobs:
            return
        for blob, text in zip(blobs, read_files(self.clone, blobs), strict=True):
            self.parsed[blob] = raw_imports(text)

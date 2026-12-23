from pathlib import Path

import pytest
from sample_history import CORE, Sample

from ctm.history import GitError, git
from ctm.imports import ImportReader, distances, import_edges, raw_imports


def edges(files: dict[str, str], root: str = "src") -> dict[str, set[str]]:
    return import_edges({p: raw_imports(text) for p, text in files.items()}, root)


def test_plain_import_also_runs_the_parent_packages() -> None:
    files = {
        "src/p/__init__.py": "",
        "src/p/q/__init__.py": "",
        "src/p/q/m.py": "",
        "tests/test_a.py": "import os\nimport p.q.m\n",
    }
    assert edges(files)["tests/test_a.py"] == {
        "src/p/__init__.py",
        "src/p/q/__init__.py",
        "src/p/q/m.py",
    }


def test_from_import_tells_modules_from_names() -> None:
    files = {
        "src/p/__init__.py": "",
        "src/p/m.py": "",
        "tests/test_a.py": "from p import m, something\n",
    }
    assert edges(files)["tests/test_a.py"] == {"src/p/__init__.py", "src/p/m.py"}


def test_relative_and_star_imports() -> None:
    files = {
        "src/p/__init__.py": "from .m import *\n",
        "src/p/m.py": "",
        "src/p/q/__init__.py": "from . import n\n",
        "src/p/q/n.py": "from ..m import x\n",
    }
    found = edges(files)
    assert found["src/p/__init__.py"] == {"src/p/m.py"}
    assert "src/p/q/n.py" in found["src/p/q/__init__.py"]
    assert "src/p/m.py" in found["src/p/q/n.py"]


def test_flat_layout_and_imports_inside_functions() -> None:
    files = {"p/__init__.py": "", "p/m.py": "", "p/tests/test_m.py": "def f():\n    import p.m\n"}
    assert "p/m.py" in edges(files, ".")["p/tests/test_m.py"]


def test_test_helpers_are_followed() -> None:
    files = {
        "src/p/__init__.py": "",
        "tests/base.py": "import p\n",
        "tests/test_a.py": "from tests.base import X\n",
    }
    assert distances(edges(files), ["src/p/__init__.py"])["tests/test_a.py"] == 2


def test_a_file_that_does_not_parse_imports_nothing() -> None:
    assert raw_imports("def broken(:\n") == ()
    assert raw_imports("x = 1\0") == ()
    assert raw_imports("x" + ".a" * 200_000) == ()  # nested too deeply


def test_too_many_dots_are_ignored() -> None:
    assert edges({"src/p/m.py": "from .... import x\n"})["src/p/m.py"] == set()


def test_distances_are_shortest_and_survive_a_cycle() -> None:
    graph = {"t": {"a"}, "a": {"b"}, "b": {"a", "c"}, "c": set[str](), "far": {"t"}, "no": {"no"}}
    assert distances(graph, ["c"]) == {"c": 0, "b": 1, "a": 2, "t": 3, "far": 4}
    assert distances(graph, ["c", "a"])["t"] == 1


def test_reader_parses_each_version_of_a_file_once(
    sample: Sample, monkeypatch: pytest.MonkeyPatch
) -> None:
    reader = ImportReader(sample.clone, ["src", "tests"])
    assert (0, "re", ()) not in reader.at(sample.shas[0])[CORE]
    assert (0, "re", ()) in reader.at(sample.shas[2])[CORE]
    monkeypatch.setattr("ctm.imports.raw_imports", None)  # fails if anything is parsed again
    assert set(reader.at(sample.shas[0])) >= {CORE, "tests/test_misc.py"}


def test_reader_fetches_missing_contents_in_one_go(
    sample: Sample, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git(sample.clone, "config", "uploadpack.allowFilter", "true")
    git(sample.clone, "config", "uploadpack.allowAnySHA1InWant", "true")
    url = sample.clone.as_uri()
    git(tmp_path, "clone", "-q", "--filter=blob:none", "--no-checkout", url, "partial")
    trace = tmp_path / "trace"
    monkeypatch.setenv("GIT_TRACE", trace.as_posix())
    reader = ImportReader(tmp_path / "partial", ["src", "tests"])
    reader.fetch(sample.shas)
    found = reader.at(sample.shas[2])
    assert (0, "re", ()) in found[CORE]
    assert trace.read_text().count("built-in: git fetch") == 1


def test_reader_fails_loudly_when_contents_cannot_be_read(sample: Sample) -> None:
    reader = ImportReader(sample.clone, ["src"])
    with pytest.raises(GitError):
        reader._parse(["0" * 40])  # pyright: ignore[reportPrivateUsage]

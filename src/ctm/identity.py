"""Test identity across commits.

A test is its JUnit id, `classname::name`, where pytest builds the classname from
the test file path (slashes to dots, `.py` dropped) plus any class. When a commit
renames or moves a test file, ids from before the commit are mapped to the new file
so a test's history carries on. Parameter ids are kept as they are.
"""

from collections.abc import Iterable, Mapping
from pathlib import Path

from ctm.history import git


def module_name(path: str) -> str:
    """`tests/sub/test_a.py` -> `tests.sub.test_a`."""
    return path.removesuffix(".py").replace("/", ".")


def renamed_files(repo: Path, parent: str, commit: str) -> dict[str, str]:
    """Python files renamed or moved by `commit`: {old path: new path}."""
    return parse_renames(git(repo, "diff", "-M", "--name-status", "--no-color", parent, commit))


def parse_renames(name_status: str) -> dict[str, str]:
    renames: dict[str, str] = {}
    for line in name_status.splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and parts[0].startswith("R") and parts[1].endswith(".py"):
            renames[parts[1]] = parts[2]
    return renames


def remap_id(test_id: str, modules: Mapping[str, str]) -> str:
    classname, sep, name = test_id.partition("::")
    for old, new in modules.items():
        if classname == old or classname.startswith(old + "."):
            return new + classname[len(old) :] + sep + name
    return test_id


def remap_ids(test_ids: Iterable[str], renames: Mapping[str, str]) -> dict[str, str]:
    """{old id: id after the renames}, for ids from before the commit."""
    modules = {module_name(old): module_name(new) for old, new in renames.items()}
    return {t: remap_id(t, modules) for t in test_ids}

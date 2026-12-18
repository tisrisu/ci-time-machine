"""Per-repo settings, read from `repos/<name>.toml`.

Repo-specific knowledge (where the code lives, how to run its tests) lives here,
not in code.
"""

import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import cast


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class RepoConfig:
    name: str
    url: str
    branch: str = "main"
    source_dirs: tuple[str, ...] = ("src",)
    # Folder put on PYTHONPATH when the project is not installed ("." for flat layouts).
    import_root: str = "src"
    test_dirs: tuple[str, ...] = ("tests",)
    extras: tuple[str, ...] = ()
    # Dependency groups to install; empty means the first of "tests", "test" that exists.
    groups: tuple[str, ...] = ()
    requirement_files: tuple[str, ...] = ()
    test_deps: tuple[str, ...] = ("pytest",)
    pytest_args: tuple[str, ...] = ()
    deselect: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict[str, str])
    timeout: int = 600
    # Long suites: a mutant runs only the test files that cover its line.
    select_by_coverage: bool = False
    mutant_cap: int = 200  # per commit; above it, a sample seeded with the sha
    suite_seconds: int = 10  # typical clean run, only used to balance shards


def _check(key: str, value: object, default: object) -> object:
    if isinstance(default, tuple):
        items = cast(list[object], value) if isinstance(value, list) else None
        if items is None or not all(isinstance(v, str) for v in items):
            raise ConfigError(f"{key}: expected a list of strings")
        return tuple(items)
    if isinstance(default, dict):
        table = cast(dict[object, object], value) if isinstance(value, dict) else None
        if table is None or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in table.items()
        ):
            raise ConfigError(f"{key}: expected a table of strings")
        return dict(table)
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise ConfigError(f"{key}: expected true or false")
        return value
    if isinstance(default, int):
        if type(value) is not int or value <= 0:
            raise ConfigError(f"{key}: expected a positive integer")
        return value
    if not isinstance(value, str) or not value:
        raise ConfigError(f"{key}: expected a non-empty string")
    return value


def parse_config(data: dict[str, object]) -> RepoConfig:
    defaults = RepoConfig(name="x", url="x")
    known = {f.name for f in fields(RepoConfig)}
    unknown = sorted(set(data) - known)
    if unknown:
        raise ConfigError(f"unknown keys: {', '.join(unknown)}")
    for required in ("name", "url"):
        if required not in data:
            raise ConfigError(f"{required}: missing")
    values = {k: _check(k, v, getattr(defaults, k)) for k, v in data.items()}
    return RepoConfig(**values)  # pyright: ignore[reportArgumentType]


def load_config(name_or_path: str, repos_dir: Path = Path("repos")) -> RepoConfig:
    path = Path(name_or_path)
    if path.suffix != ".toml":
        path = repos_dir / f"{name_or_path}.toml"
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    try:
        return parse_config(data)
    except ConfigError as exc:
        raise ConfigError(f"{path}: {exc}") from exc

from pathlib import Path

import pytest

from ctm.config import ConfigError, RepoConfig, load_config, parse_config

REPOS = Path(__file__).parents[1] / "repos"


def test_minimal_defaults() -> None:
    cfg = parse_config({"name": "x", "url": "https://example.com/x"})
    assert cfg == RepoConfig(name="x", url="https://example.com/x")
    assert cfg.test_deps == ("pytest",)


def test_full() -> None:
    cfg = parse_config({"name": "x", "url": "u", "extras": ["a"], "env": {"K": "v"}, "timeout": 30})
    assert cfg.extras == ("a",) and cfg.env == {"K": "v"} and cfg.timeout == 30


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"url": "u"}, "name: missing"),
        ({"name": "x", "url": "u", "colour": "red"}, "unknown keys: colour"),
        ({"name": "x", "url": "u", "extras": "a"}, "extras: expected a list"),
        ({"name": "x", "url": "u", "extras": [1]}, "extras: expected a list"),
        ({"name": "x", "url": "u", "env": {"K": 1}}, "env: expected a table"),
        ({"name": "x", "url": "u", "env": "K"}, "env: expected a table"),
        ({"name": "x", "url": "u", "timeout": 0}, "timeout: expected a positive"),
        ({"name": "x", "url": "u", "timeout": True}, "timeout: expected a positive"),
        ({"name": "x", "url": "u", "select_by_coverage": 1}, "select_by_coverage: expected true"),
        ({"name": "", "url": "u"}, "name: expected a non-empty"),
    ],
)
def test_invalid(data: dict[str, object], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        parse_config(data)


def test_load_errors(tmp_path: Path) -> None:
    bad = tmp_path / "bad.toml"
    bad.write_text("name = ")
    with pytest.raises(ConfigError, match=r"bad\.toml"):
        load_config(str(bad))
    with pytest.raises(ConfigError, match="nothere"):
        load_config("nothere", tmp_path)
    invalid = tmp_path / "inv.toml"
    invalid.write_text('name = "x"\n')
    with pytest.raises(ConfigError, match=r"inv\.toml: url: missing"):
        load_config(str(invalid))


@pytest.mark.parametrize("path", sorted(REPOS.glob("*.toml")), ids=lambda p: p.stem)
def test_shipped_configs_load(path: Path) -> None:
    assert load_config(str(path)).name == path.stem

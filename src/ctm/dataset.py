"""The dataset: Parquet tables, written per commit as shards, then merged with a manifest.

Schema v1. Timing columns are listed in TIMING so reproducibility checks can leave
them out: everything else must be identical when a build is repeated.
"""

import hashlib
import itertools
import json
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from ctm import __version__

SCHEMA_VERSION = 1
ROW_GROUP = 1_000_000

_S, _I, _F, _B = pa.string(), pa.int64(), pa.float64(), pa.bool_()

SCHEMAS: dict[str, pa.Schema] = {
    "repos": pa.schema([("repo", _S), ("url", _S), ("branch", _S), ("config_hash", _S)]),
    "commits": pa.schema(
        [
            ("repo", _S),
            ("sha", _S),
            ("parent", _S),
            ("position", _I),  # index in the branch's full first-parent history
            ("committed_at", _S),
            ("changed_files", _I),
            ("changed_lines", _I),
            ("python", _S),
            ("strategy", _S),
            ("install_ok", _B),
            ("baseline_ok", _B),
            ("tests", _I),
            ("mutants", _I),
            ("tree_clean", _B),  # no mutant left in any file after labelling
            ("baseline_seconds", _F),
            ("overhead_seconds", _F),
        ]
    ),
    "tests": pa.schema(
        [
            ("repo", _S),
            ("sha", _S),
            ("test_id", _S),
            ("outcome_1", _S),
            ("outcome_2", _S),
            ("flaky", _B),
            ("seconds", _F),
        ]
    ),
    "mutants": pa.schema(
        [
            ("repo", _S),
            ("sha", _S),
            ("mutant_id", _S),
            ("file", _S),
            ("line", _I),
            ("kind", _S),
            ("operator", _S),
            ("before", _S),
            ("after", _S),
            ("status", _S),
            ("tests_run", _I),
            ("catchers", _I),
            ("seconds", _F),
        ]
    ),
    "kills": pa.schema([("repo", _S), ("sha", _S), ("mutant_id", _S), ("test_id", _S)]),
    "coverage": pa.schema(
        [("repo", _S), ("sha", _S), ("test_id", _S), ("file", _S), ("lines", _S)]
    ),
}
TABLES = tuple(SCHEMAS)
TIMING = frozenset({"seconds", "baseline_seconds", "overhead_seconds"})
# Rows are sorted on these so a shard's bytes do not depend on worker timing.
_SORT = {
    "repos": ["repo"],
    "commits": ["position"],
    "tests": ["test_id"],
    "mutants": ["mutant_id"],
    "kills": ["mutant_id", "test_id"],
    "coverage": ["test_id", "file"],
}

Row = dict[str, Any]


def to_table(name: str, rows: Sequence[Row]) -> pa.Table:
    schema = SCHEMAS[name]
    table = pa.Table.from_pylist(list(rows), schema=schema)
    # pyarrow-stubs leave some parameter types unknown; the ignores below are for that.
    return table.sort_by([(c, "ascending") for c in _SORT[name]])  # pyright: ignore[reportUnknownMemberType]


def write_shard(folder: Path, tables: Mapping[str, Sequence[Row]]) -> None:
    """All tables of one commit. A shard is complete once `done` exists."""
    folder.mkdir(parents=True, exist_ok=True)
    for name in TABLES:
        if name != "repos":
            path = folder / f"{name}.parquet"
            pq.write_table(to_table(name, tables.get(name, [])), path)  # pyright: ignore[reportUnknownMemberType]
    (folder / "done").write_text("", encoding="utf-8")


def shard_done(folder: Path) -> bool:
    return (folder / "done").exists()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _batches(path: Path) -> Iterator[pa.Table]:
    with pq.ParquetFile(path) as file:
        for batch in file.iter_batches(ROW_GROUP):  # pyright: ignore[reportUnknownMemberType]
            yield pa.Table.from_batches([batch])


def merge(
    shards: Sequence[Path],
    repos: Sequence[Row],
    out: Path,
    extra: Mapping[str, object],
    base: Path | None = None,
) -> dict[str, object]:
    """Merge finished shards (by repo, in commit order) into `out/<table>.parquet` plus
    manifest.json, after the rows of an earlier dataset `base` if there is one.
    Written in row groups of about ROW_GROUP rows, so memory stays bounded."""
    out.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    files: dict[str, str] = {}

    def order(shard: Path) -> tuple[str, int]:
        [row] = read(shard, "commits").select(["repo", "position"]).to_pylist()
        return row["repo"], row["position"]

    by_commit = sorted(shards, key=order)
    for name in TABLES:
        path = out / f"{name}.parquet"
        if name == "repos":
            tables = iter([to_table(name, repos)])
        else:
            old = _batches(base / path.name) if base else iter(())
            tables = itertools.chain(old, (read(s, name) for s in by_commit))
        counts[name] = 0
        with pq.ParquetWriter(path, SCHEMAS[name], compression="zstd") as writer:
            group: list[pa.Table] = []
            for table in tables:
                group.append(table)
                counts[name] += table.num_rows
                if sum(t.num_rows for t in group) >= ROW_GROUP:
                    writer.write_table(pa.concat_tables(group))
                    group = []
            if group:
                writer.write_table(pa.concat_tables(group))
        files[path.name] = sha256_file(path)
    manifest: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "tool_version": __version__,
        **extra,
        "rows": counts,
        "sha256": files,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def read(folder: Path, name: str) -> pa.Table:
    return pq.read_table(folder / f"{name}.parquet")  # pyright: ignore[reportUnknownMemberType]


def without_timing(table: pa.Table) -> pa.Table:
    return table.drop_columns([c for c in table.column_names if c in TIMING])


def same_tables(a: Path, b: Path, shas: Sequence[str] | None = None) -> dict[str, bool]:
    """Per table: equal apart from timing columns (and only for `shas`, when given)."""
    result: dict[str, bool] = {}
    for name in TABLES:
        if name == "repos":
            continue
        ta, tb = without_timing(read(a, name)), without_timing(read(b, name))
        if shas is not None:
            keep = pa.array(list(shas))
            ta = ta.filter(pc.is_in(ta["sha"], keep))  # pyright: ignore[reportUnknownMemberType]
            tb = tb.filter(pc.is_in(tb["sha"], keep))  # pyright: ignore[reportUnknownMemberType]
        result[name] = bool(ta.equals(tb))
    return result


def compare_builds(a: Path, b: Path) -> dict[str, object]:
    """Repeat-build check on the commits both builds hold.

    Tables must match apart from timing columns. Mutants that timed out in either
    build are left out (with their kills), and how often a mutant timed out in only
    one build is reported as the timeout flip rate.
    """

    def shas_of(folder: Path) -> set[str]:
        return {str(s) for s in read(folder, "commits")["sha"].to_pylist()}

    shas = sorted(shas_of(a) & shas_of(b))
    keep = pa.array(shas)

    def rows(folder: Path, name: str) -> list[Row]:
        table = without_timing(read(folder, name))
        return table.filter(pc.is_in(table["sha"], keep)).to_pylist()  # pyright: ignore[reportUnknownMemberType]

    status_a = {r["mutant_id"]: r["status"] for r in rows(a, "mutants")}
    status_b = {r["mutant_id"]: r["status"] for r in rows(b, "mutants")}
    timed_out = {m for d in (status_a, status_b) for m, s in d.items() if s == "timeout"}
    flips = sum(
        1
        for m in status_a.keys() & status_b.keys()
        if (status_a[m] == "timeout") != (status_b[m] == "timeout")
    )
    same: dict[str, bool] = {}
    for name in TABLES:
        if name == "repos":
            continue
        ra, rb = rows(a, name), rows(b, name)
        if name in ("mutants", "kills"):
            ra = [r for r in ra if r["mutant_id"] not in timed_out]
            rb = [r for r in rb if r["mutant_id"] not in timed_out]
        same[name] = sorted(map(repr, ra)) == sorted(map(repr, rb))
    compared = len(status_a.keys() | status_b.keys())
    return {
        "commits": len(shas),
        "same": same,
        "mutants": compared,
        "timeout_flips": flips,
        "timeout_flip_rate": flips / compared if compared else 0.0,
    }

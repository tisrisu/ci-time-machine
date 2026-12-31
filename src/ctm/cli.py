"""Command line entry point: `ctm`."""

import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Literal

import typer

from ctm import __version__
from ctm.backtest import Part, backtest, dataset_version, main_table
from ctm.build import ShardError, build_shards, merge_repos
from ctm.build import build as build_dataset
from ctm.config import RepoConfig, load_config
from ctm.dataset import Row
from ctm.gaps import draw
from ctm.history import ensure_clone, first_parent_commits, sample_evenly
from ctm.label import Cache
from ctm.llm import MODELS
from ctm.screen import commit_by_sha, read_records, report, run_screen, summarize
from ctm.shards import plan_shards, planned_commits
from ctm.validate import validate as find_problems
from ctm.write_tests import ask_all, check_state, judge_all

app = typer.Typer(no_args_is_help=True, add_completion=False)


def _show_version(value: bool) -> None:
    if value:
        typer.echo(f"ctm {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option("--version", callback=_show_version, is_eager=True, help="Show the version."),
    ] = False,
) -> None:
    """CI Time Machine: replay test-selection strategies through a repo's history."""


@app.command()
def screen(
    repo: Annotated[str, typer.Argument(help="Config name in repos/ or a path to a .toml file.")],
    sample: Annotated[int, typer.Option(help="Commits to sample, spread evenly.")] = 30,
    since: Annotated[str | None, typer.Option(help="Only commits after this date.")] = None,
    commits: Annotated[
        str | None, typer.Option(help="Comma-separated shas instead of a sample.")
    ] = None,
    workers: Annotated[int, typer.Option(min=1)] = 2,
    out: Annotated[Path | None, typer.Option(help="JSONL output.")] = None,
    work: Annotated[Path, typer.Option(help="Clones, work trees and environments.")] = Path(
        ".work"
    ),
) -> None:
    """Install and run a repo's tests across its history and report how reliable that is."""
    cfg = load_config(repo)
    work = work.resolve()
    clone = ensure_clone(cfg.url, work / "clones" / cfg.name)
    if commits:
        chosen = [commit_by_sha(clone, sha.strip()) for sha in commits.split(",") if sha.strip()]
    else:
        chosen = sample_evenly(first_parent_commits(clone, f"origin/{cfg.branch}", since), sample)
    out = out or Path("data/screen") / f"{cfg.name}.jsonl"
    records = run_screen(clone, cfg, chosen, out, work, workers, typer.echo)
    shas = {c.sha for c in chosen}
    typer.echo(report([summarize([r for r in records if r["commit"] in shas])]))


@app.command("screen-report")
def screen_report(files: list[Path]) -> None:
    """Print a summary table for screening results."""
    typer.echo(report([summarize(read_records(f)) for f in files]))


@app.command()
def build(
    repo: Annotated[str, typer.Argument(help="Config name in repos/ or a path to a .toml file.")],
    commits: Annotated[int, typer.Option(min=1, help="The latest N first-parent commits.")] = 50,
    workers: Annotated[int, typer.Option(min=1)] = 2,
    out: Annotated[Path | None, typer.Option(help="Dataset folder.")] = None,
    work: Annotated[Path, typer.Option(help="Clones, work trees, environments, cache.")] = Path(
        ".work"
    ),
) -> None:
    """Label a repo's recent history with planted bugs and write the dataset."""
    cfg = load_config(repo)
    work = work.resolve()
    clone = ensure_clone(cfg.url, work / "clones" / cfg.name)
    chosen = first_parent_commits(clone, f"origin/{cfg.branch}")[-commits:]
    out = (out or Path("data/dataset") / cfg.name).resolve()
    manifest = build_dataset(clone, cfg, chosen, out, work, workers, typer.echo)
    typer.echo(f"rows: {manifest['rows']}")


@app.command("plan-shards")
def plan_shards_command(
    repos: Annotated[list[str], typer.Argument(help="Config names in repos/.")],
    commits: Annotated[int, typer.Option(min=1, help="The latest N commits per repo.")] = 300,
    minutes: Annotated[int, typer.Option(min=1, help="Work per shard, run one by one.")] = 120,
    base: Annotated[
        Path | None, typer.Option(help="Plan only commits after the ones in this dataset.")
    ] = None,
    out: Annotated[Path, typer.Option(help="Plan file.")] = Path("plan.json"),
    work: Annotated[Path, typer.Option(help="Clones.")] = Path(".work"),
) -> None:
    """Fix the commits to build and split them into balanced shards."""
    configs = [load_config(r) for r in repos]
    clones = [(c, ensure_clone(c.url, work.resolve() / "clones" / c.name)) for c in configs]
    after = None
    if base is not None:
        ranges = json.loads((base / "manifest.json").read_text(encoding="utf-8"))["repos"]
        after = {name: r["last_commit"] for name, r in ranges.items()}
    plan = plan_shards(clones, commits, minutes * 60, after)
    out.write_text(json.dumps(plan, indent=1), encoding="utf-8")
    for name, chosen in plan["repos"].items():
        mutants, jobs = sum(c["mutants"] for c in chosen), len({c["shard"] for c in chosen})
        typer.echo(f"{name}: {len(chosen)} commits, {mutants} mutants, {jobs} shards")


@app.command("build-shard")
def build_shard(
    plan: Annotated[Path, typer.Argument(help="File from plan-shards.")],
    repo: str,
    shard: int,
    workers: Annotated[int, typer.Option(min=1)] = 2,
    out: Annotated[Path, typer.Option(help="Gets a folder shard-<repo>-<shard>.")] = Path("run"),
    work: Annotated[Path, typer.Option(help="Clone, work trees, environments.")] = Path(".work"),
) -> None:
    """Build one shard of a plan. Run it again on the same folder to resume."""
    cfg, work, out = load_config(repo), work.resolve(), out.resolve()
    chosen = planned_commits(json.loads(plan.read_text(encoding="utf-8")), cfg.name, shard)
    clone = ensure_clone(cfg.url, work / "clones" / cfg.name)
    mine = out / f"shard-{cfg.name}-{shard}"  # one folder per job: finished commits, mutant cache
    cache = Cache(mine / "cache")
    build_shards(clone, cfg, chosen, mine / "shards", cache, work, workers, typer.echo)


@app.command()
def merge(
    plan: Annotated[Path, typer.Argument(help="File from plan-shards.")],
    run: Annotated[Path, typer.Argument(help="Folder holding all jobs' shards.")],
    out: Annotated[Path, typer.Argument(help="Dataset folder to write.")],
    base: Annotated[Path | None, typer.Option(help="Earlier dataset to add to.")] = None,
) -> None:
    """Merge every shard of a plan into one dataset."""
    data = json.loads(plan.read_text(encoding="utf-8"))
    parts = [
        (
            load_config(name),
            planned_commits(data, name),
            # Each commit is read only from the job it was planned for.
            [run / f"shard-{name}-{c['shard']}" / "shards" / c["sha"] for c in commits],
        )
        for name, commits in sorted(data["repos"].items())
    ]
    try:
        manifest = merge_repos(parts, out, base)
    except ShardError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"rows: {manifest['rows']}")


@app.command()
def validate(folder: Annotated[Path, typer.Argument(help="Dataset folder.")]) -> None:
    """Check a dataset's files, schema, counts and cross-references."""
    problems = find_problems(folder)
    for problem in problems:
        typer.echo(problem, err=True)
    if problems:
        raise typer.Exit(1)
    typer.echo(f"{folder}: valid")


def _repos(folder: Path, repo: list[str] | None, work: Path) -> list[tuple[RepoConfig, Path]]:
    """Config and clone of the chosen repos, or of every repo in the dataset."""
    names = repo or sorted(json.loads((folder / "manifest.json").read_text("utf-8"))["repos"])
    for name in [] if repo else names:  # only the user may name a config by its path
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            typer.echo(f"bad repo name in the dataset: {name!r}", err=True)
            raise typer.Exit(1)
    configs = [load_config(name) for name in names]
    if len({c.name for c in configs}) < len(configs):  # "Black" and "black" on Windows
        typer.echo("a repo is listed twice", err=True)
        raise typer.Exit(1)
    return [(c, ensure_clone(c.url, work.resolve() / "clones" / c.name)) for c in configs]


@app.command("backtest")
def backtest_command(
    folder: Annotated[Path, typer.Argument(help="Dataset folder.")],
    repo: Annotated[
        list[str] | None, typer.Option(help="Config name or path; default: every repo in it.")
    ] = None,
    out: Annotated[Path, typer.Option(help="Folder for the results.")] = Path("data/backtest"),
    work: Annotated[Path, typer.Option(help="Clones.")] = Path(".work"),
    part: Annotated[
        Part, typer.Option(help="The first 30% of each repo's commits, the rest, or all.")
    ] = "all",
    ranker: Annotated[
        Path | None, typer.Option(help="Settings from `ctm tune`: score the ranker as well.")
    ] = None,
) -> None:
    """Replay every test ordering through a dataset's history and score it."""
    if ranker and part != "held-out":
        typer.echo("--ranker needs --part held-out: its settings come from the others", err=True)
        raise typer.Exit(1)
    repos = _repos(folder, repo, work)
    more = None
    if ranker:
        from ctm import ranker as model  # needs the dependency group `ranker`

        history = {cfg.name: model.frames(folder, cfg, clone) for cfg, clone in repos}
        more = model.held_out_orders(history, model.read_settings(ranker))
    try:
        results = backtest(folder, repos, out, part, more)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(main_table(results))


@app.command("tune")
def tune_command(
    folder: Annotated[Path, typer.Argument(help="Dataset folder.")],
    repo: Annotated[
        list[str] | None, typer.Option(help="Config name or path; default: every repo in it.")
    ] = None,
    out: Annotated[Path, typer.Option(help="File for the settings.")] = Path("data/ranker.json"),
    work: Annotated[Path, typer.Option(help="Clones.")] = Path(".work"),
) -> None:
    """Pick the ranker's settings on the first 30% of each repo's commits."""
    from ctm import ranker as model  # needs the dependency group `ranker`

    repos = _repos(folder, repo, work)
    history = {c.name: model.frames(folder, c, clone, tuning_only=True) for c, clone in repos}
    found = {"dataset": dataset_version(folder), **model.tune(history)}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(found, indent=1) + "\n", encoding="utf-8", newline="\n")
    for name, own in found["repos"].items():
        typer.echo(f"{name}: {own['chosen']}")


@app.command("gaps")
def gaps_command(
    folder: Annotated[Path, typer.Argument(help="Dataset folder.")],
    repo: Annotated[str, typer.Argument(help="Config name in repos/ or a path to a .toml file.")],
    out: Annotated[Path, typer.Option(help="File for the bugs.")] = Path("data/gaps.json"),
    work: Annotated[Path, typer.Option(help="Clone, work tree, environment.")] = Path(".work"),
) -> None:
    """Draw planted bugs that a repo's whole suite misses, for a model to write tests."""
    ((cfg, clone),) = _repos(folder, [repo], work)
    found = draw(folder, cfg, clone, work.resolve() / "gaps" / cfg.name, typer.echo)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(found, indent=1) + "\n", encoding="utf-8", newline="\n")
    typer.echo(", ".join(f"{len(rows)} {name}" for name, rows in found["repos"][cfg.name].items()))


def _bugs(gaps: Path, groups: Sequence[str]) -> list[tuple[RepoConfig, Row]]:
    repos = json.loads(gaps.read_text(encoding="utf-8"))["repos"]
    configs = {name: load_config(name) for name in repos}
    return [(configs[n], row) for n, found in repos.items() for g in groups for row in found[g]]


@app.command("write-tests")
def write_tests_command(
    gaps: Annotated[Path, typer.Argument(help="File from `ctm gaps`.")],
    state: Annotated[Path, typer.Argument(help="Folder with the answers and verdicts so far.")],
    model: Annotated[Literal["hosted", "small"], typer.Option()],
    bugs: Annotated[Literal["practice", "score"], typer.Option()],
    work: Annotated[Path, typer.Option(help="Clones, work trees.")] = Path(".work"),
) -> None:
    """Ask a model for the next test for every bug that needs one. Runs none of them."""
    check_state(state)
    rows = _bugs(gaps, [bugs])
    # The control only for the hosted model, which decides.
    if not ask_all(MODELS[model], rows, state, work.resolve(), model == "hosted", typer.echo):
        raise typer.Exit(1)


@app.command("judge-tests")
def judge_tests_command(
    gaps: Annotated[Path, typer.Argument(help="File from `ctm gaps`.")],
    state: Annotated[Path, typer.Argument(help="Folder with the answers and verdicts so far.")],
    work: Annotated[Path, typer.Option(help="Clones, environments.")] = Path(".work"),
) -> None:
    """Run every answer that has no verdict yet, in a container. Linux with Docker only."""
    check_state(state)
    if not judge_all(_bugs(gaps, ["score", "practice"]), state, work.resolve(), typer.echo):
        raise typer.Exit(1)

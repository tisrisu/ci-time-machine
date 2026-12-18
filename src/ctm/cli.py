"""Command line entry point: `ctm`."""

from pathlib import Path
from typing import Annotated

import typer

from ctm import __version__
from ctm.build import build as build_dataset
from ctm.config import load_config
from ctm.history import ensure_clone, first_parent_commits, sample_evenly
from ctm.screen import commit_by_sha, read_records, report, run_screen, summarize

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

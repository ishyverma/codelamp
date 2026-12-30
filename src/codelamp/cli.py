"""The command line."""

import json
import tempfile
from enum import StrEnum
from importlib.metadata import version
from pathlib import Path
from statistics import fmean, median
from typing import TYPE_CHECKING, Annotated, NoReturn

import typer
from rich.console import Console
from rich.progress import Progress
from rich.table import Table

from codelamp.answer import Answer
from codelamp.engine import Codelamp, CodelampError

if TYPE_CHECKING:
    from codelamp.bench.data import BenchTask

app = typer.Typer(
    help="Finds the code that matters for a task, within a strict token budget.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
)
_errors = Console(stderr=True, highlight=False)


class Split(StrEnum):
    tune = "tune"
    report = "report"
    all = "all"


def _fail(error: Exception) -> NoReturn:
    _errors.print(f"Error: {error}", markup=False)
    raise typer.Exit(1)


def _show_version(wanted: bool) -> None:
    if wanted:
        typer.echo(version("codelamp"))
        raise typer.Exit


@app.callback()
def main(
    _: Annotated[
        bool,
        typer.Option("--version", help="Print the version.", callback=_show_version, is_eager=True),
    ] = False,
) -> None:
    pass


@app.command()
def search(
    task: Annotated[str, typer.Argument(help="A question, or the full text of a bug report.")],
    project: Annotated[Path, typer.Argument(help="The project folder.")] = Path(),
    max_tokens: Annotated[int, typer.Option(help="Upper limit for the whole answer.")] = 4000,
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON for scripts.")] = False,
) -> None:
    """Print the code that matters for a task."""
    try:
        answer: Answer = Codelamp(project).find(task, max_tokens)
    except CodelampError as error:
        _fail(error)
    typer.echo(json.dumps(answer.to_dict(), indent=2) if as_json else answer.render(), nl=as_json)
    if not as_json:
        _errors.print(
            f"Code shown: {len(answer.picks)}. Other files named: {len(answer.others)}."
            f" At most {answer.tokens} of {max_tokens} tokens."
        )


def _report(project: Path) -> bool:
    from codelamp.setup import check

    fine = True
    for works, message in check(project):
        fine = fine and works is not False
        status = {True: "ok  ", False: "FAIL", None: "note"}[works]
        _errors.print(f"{status}  {message}", markup=False, soft_wrap=True)
    return fine


@app.command()
def setup(
    project: Annotated[Path, typer.Argument(help="The project folder.")] = Path(),
) -> None:
    """Check that everything works, then connect Claude Code to codelamp for this project."""
    from codelamp.setup import connect

    if not _report(project):
        _fail(CodelampError("Nothing was connected. Fix the problem above and run this again."))
    try:
        connect(project)
    except CodelampError as error:
        _fail(error)
    _errors.print("Connected. Start a new Claude Code session in this project to use it.")


@app.command()
def doctor(
    project: Annotated[Path, typer.Argument(help="The project folder.")] = Path(),
) -> None:
    """Say what works and what does not, by really using each part."""
    if not _report(project):
        raise typer.Exit(1)


@app.command()
def remove(
    project: Annotated[Path, typer.Argument(help="The project folder.")] = Path(),
) -> None:
    """Undo setup and delete the project's index. Your code is not touched."""
    from codelamp.setup import disconnect

    removed = disconnect(project)
    _errors.print(
        f"Removed {' and '.join(removed)}." if removed else "There was nothing to remove."
    )


@app.command()
def mcp(
    project: Annotated[Path, typer.Argument(help="The project folder.")] = Path(),
) -> None:
    """Run the MCP server that coding agents connect to."""
    from codelamp.server import create_server

    try:
        create_server(project).run()
    except CodelampError as error:
        _fail(error)


@app.command()
def ui(
    project: Annotated[Path, typer.Argument(help="The project folder.")] = Path(),
    port: Annotated[int, typer.Option(help="0 picks a free one.", min=0, max=65535)] = 0,
    open_browser: Annotated[
        bool, typer.Option("--open/--no-open", help="Open the page in your browser.")
    ] = True,
) -> None:
    """Open a page that shows which code is picked, why, and what grep finds instead."""
    from codelamp.web import serve

    try:
        serve(project, port, open_browser, lambda url: _errors.print(f"{url}  (Ctrl+C to stop)"))
    except CodelampError as error:
        _fail(error)


@app.command()
def bench(
    split: Annotated[Split, typer.Option(help="Tune on one half, report the other.")] = Split.all,
    max_tokens: Annotated[int, typer.Option(help="Budget given to every method.")] = 4000,
    limit: Annotated[int | None, typer.Option(min=1, help="Run only the first N tasks.")] = None,
    workers: Annotated[int | None, typer.Option(min=1, help="Tasks to run at once.")] = None,
    tiktoken: Annotated[
        bool, typer.Option("--tiktoken", help="Count with OpenAI's tokenizer instead.")
    ] = False,
    output: Annotated[Path | None, typer.Option(help="Save every task's scores here.")] = None,
    baseline: Annotated[
        Path | None,
        typer.Option(help="Fail if codelamp scores more than 2 points below this file."),
    ] = None,
    agent: Annotated[
        bool, typer.Option("--agent", help="Run Claude Code on the tasks, using your own plan.")
    ] = False,
    runs: Annotated[int, typer.Option(min=1, help="With --agent: runs per task.")] = 3,
    model: Annotated[str, typer.Option(help="With --agent: the Claude model.")] = "haiku",
) -> None:
    """Compare codelamp with grep and semble on real issues.

    Uses no AI model unless --agent is given. An agent run can be stopped and continued by
    giving the same --output file again.
    """
    from codelamp.bench import data

    try:
        with Progress(console=_errors) as progress:
            tasks = data.load_tasks(split.value)[:limit]
            step = progress.add_task("Downloading projects", total=len(tasks))
            data.fetch(tasks, lambda: progress.advance(step))
            if agent:
                tables = _agent_bench(progress, tasks, runs, model, workers, output)
            else:
                tables = [
                    _retrieval_bench(
                        progress, tasks, max_tokens, workers, tiktoken, output, baseline
                    )
                ]
    except CodelampError as error:
        _fail(error)
    for table in tables:
        Console().print(table)


def _title(tasks: "list[BenchTask]") -> str:
    return f"{len(tasks)} issues from {len({task.project for task in tasks})} projects"


def _table(title: str, first: str, *headings: str) -> Table:
    table = Table(title=title)
    table.add_column(first, no_wrap=True)
    for heading in headings:
        table.add_column(heading, justify="right")
    return table


def _retrieval_bench(
    progress: Progress,
    tasks: "list[BenchTask]",
    max_tokens: int,
    workers: int | None,
    tiktoken: bool,
    output: Path | None,
    baseline: Path | None,
) -> Table:
    from codelamp.bench import run

    step = progress.add_task("Running tasks", total=len(tasks))
    rows = run.run(
        tasks,
        max_tokens,
        workers or run.default_workers(),
        lambda: progress.advance(step),
        tiktoken=tiktoken,
    )
    if output:
        output.write_text(json.dumps(rows, indent=1) + "\n")
    if baseline:
        run.compare(rows, json.loads(baseline.read_text()))
    unit = "tiktoken tokens" if tiktoken else "tokens"
    table = _table(
        f"{_title(tasks)}, {max_tokens} {unit}",
        "Method",
        *("Files named", "Files shown", "Lines", "Any to edit", "Tokens"),
    )
    for method, mean in run.averages(rows).items():
        shares = [f"{mean[name]:.1%}" for name in run.SCORES[:-1]]
        table.add_row(method, *shares, f"{mean['tokens']:,.0f}")
    return table


def _agent_bench(
    progress: Progress,
    tasks: "list[BenchTask]",
    runs: int,
    model: str,
    workers: int | None,
    output: Path | None,
) -> list[Table]:
    from codelamp.bench import agent, run

    step = progress.add_task("Running Claude Code", total=len(tasks) * len(agent.ARMS) * runs)
    with tempfile.TemporaryDirectory() as folder:
        rows = agent.run(
            tasks,
            agent.ARMS,
            runs,
            model,
            workers or run.default_workers(),
            output or Path(folder) / "runs.jsonl",
            lambda: progress.advance(step),
        )
    scores = agent.per_task(rows)
    summary = _table(
        f"{_title(tasks)}, {runs} runs each, {model}",
        "Setup",
        *("Tokens, average", "Tokens, median", "Calls", "Files found", "Answers right"),
    )
    for arm, by_task in scores.items():
        column = {name: [task[name] for task in by_task.values()] for name in agent.MEASURES}
        summary.add_row(
            arm,
            f"{fmean(column['tokens']):,.0f}",
            f"{median(column['tokens']):,.0f}",
            f"{fmean(column['calls']):.1f}",
            f"{fmean(column['recall']):.1%}",
            f"{fmean(column['precision']):.1%}",
        )
    ours = agent.CODELAMP.name
    gaps = _table("codelamp minus the other setup, with 95% range", "Measure", "No tool", "Semble")
    for measure in agent.MEASURES:
        cells: list[str] = []
        for other in (agent.NO_TOOL.name, agent.SEMBLE.name):
            gap = agent.difference(scores[ours], scores[other], measure)
            style = {"tokens": "+,.0f", "calls": "+.1f"}.get(measure, "+.1%")
            middle, low, high = (format(value, style) for value in gap)
            cells.append(f"{middle} ({low} to {high})")
        gaps.add_row(measure, *cells)
    return [summary, gaps]

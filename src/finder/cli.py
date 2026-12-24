"""The command line."""

import json
from enum import StrEnum
from pathlib import Path
from typing import Annotated, NoReturn

import typer
from rich.console import Console
from rich.progress import Progress
from rich.table import Table

from finder.answer import Answer
from finder.engine import Finder, FinderError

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


@app.command()
def search(
    task: Annotated[str, typer.Argument(help="A question, or the full text of a bug report.")],
    project: Annotated[Path, typer.Argument(help="The project folder.")] = Path(),
    max_tokens: Annotated[int, typer.Option(help="Upper limit for the whole answer.")] = 4000,
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON for scripts.")] = False,
) -> None:
    """Print the code that matters for a task."""
    try:
        answer: Answer = Finder(project).find(task, max_tokens)
    except FinderError as error:
        _fail(error)
    typer.echo(json.dumps(answer.to_dict(), indent=2) if as_json else answer.render(), nl=as_json)
    if not as_json:
        _errors.print(
            f"{len(answer.picks)} pieces of code, {len(answer.others)} other files,"
            f" at most {answer.tokens} of {max_tokens} tokens"
        )


@app.command()
def bench(
    split: Annotated[Split, typer.Option(help="Tune on one half, report the other.")] = Split.all,
    max_tokens: Annotated[int, typer.Option(help="Budget given to every method.")] = 4000,
    limit: Annotated[int | None, typer.Option(min=1, help="Run only the first N tasks.")] = None,
    workers: Annotated[int | None, typer.Option(min=1, help="Tasks to run at once.")] = None,
    tiktoken: Annotated[
        bool, typer.Option("--tiktoken", help="Count with OpenAI's tokenizer instead.")
    ] = False,
    output: Annotated[Path | None, typer.Option(help="Save every task's scores as JSON.")] = None,
) -> None:
    """Compare finder with grep and semble on real issues. Uses no AI model credits."""
    from finder.bench import data, run

    try:
        with Progress(console=_errors) as progress:
            tasks = data.load_tasks(split.value)[:limit]
            step = progress.add_task("Downloading projects", total=len(tasks))
            data.fetch(tasks, lambda: progress.advance(step))
            step = progress.add_task("Running tasks", total=len(tasks))
            rows = run.run(
                tasks,
                max_tokens,
                workers or run.default_workers(),
                lambda: progress.advance(step),
                tiktoken=tiktoken,
            )
    except FinderError as error:
        _fail(error)

    projects = len({task.project for task in tasks})
    unit = "tiktoken tokens" if tiktoken else "tokens"
    table = Table(title=f"{len(tasks)} issues from {projects} projects, {max_tokens} {unit}")
    table.add_column("Method", no_wrap=True)
    for heading in ("Files named", "Files shown", "Lines", "Any to edit", "Tokens"):
        table.add_column(heading, justify="right")
    for method, mean in run.averages(rows).items():
        shares = [f"{mean[name]:.1%}" for name in run.SCORES[:-1]]
        table.add_row(method, *shares, f"{mean['tokens']:,.0f}")
    Console().print(table)
    if output:
        output.write_text(json.dumps(rows, indent=1) + "\n")

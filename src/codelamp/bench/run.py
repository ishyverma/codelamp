"""Runs the benchmark in parallel and adds up the scores."""

import os
import tempfile
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from multiprocessing import get_context
from pathlib import Path
from typing import Any

from codelamp.bench.data import BenchTask, extract
from codelamp.bench.methods import Found, run_all
from codelamp.engine import CodelampError, cache_dir
from codelamp.tokens import Counter, count_tokens

Row = dict[str, Any]
SCORES = ("files_named", "files_shown", "lines_shown", "edit_named", "tokens")
_TOLERANCE = 1  # rounding
_ALLOWED_DROP = 0.02


def default_workers() -> int:
    """Half the processors, at most 4: each worker holds a model and an index in memory."""
    return max(1, min(4, (os.cpu_count() or 2) // 2))


def tiktoken_counter() -> Counter:
    """OpenAI's cl100k counter, for comparing with other published numbers."""
    os.environ.setdefault("TIKTOKEN_CACHE_DIR", str(cache_dir() / "tiktoken"))
    import tiktoken

    encoding = tiktoken.get_encoding("cl100k_base")
    return lambda text: len(encoding.encode(text, disallowed_special=()))


def score(task: BenchTask, found: Found) -> dict[str, float]:
    """How much of the marked code a method returned."""
    marked = sum(len(lines) for lines in task.gold.values())
    hit = sum(len(found.lines.get(path, set()) & lines) for path, lines in task.gold.items())
    return {
        "files_named": sum(path in found.named for path in task.gold) / len(task.gold),
        "files_shown": sum(path in found.shown for path in task.gold) / len(task.gold),
        "lines_shown": hit / marked,
        "edit_named": float(bool(task.edited & found.named)),
        "tokens": found.tokens,
    }


def run_task(task: BenchTask, budget: int, tiktoken: bool) -> list[Row]:
    count = tiktoken_counter() if tiktoken else count_tokens
    with tempfile.TemporaryDirectory(prefix="codelamp-bench-") as folder:
        root = Path(folder).resolve()
        extract(task.archive, root)
        found = run_all(root, task.issue, budget, count)
    rows: list[Row] = []
    for method, result in found.items():
        if result.tokens > budget + _TOLERANCE:
            raise CodelampError(f"{method} used {result.tokens} of {budget} tokens on {task.id}")
        about = {"task": task.id, "project": task.project, "split": task.split, "method": method}
        rows.append({**about, **score(task, result)})
    return rows


def run(
    tasks: Sequence[BenchTask],
    budget: int,
    workers: int,
    on_done: Callable[[], None],
    *,
    tiktoken: bool = False,
) -> list[Row]:
    rows: list[Row] = []
    pool = ProcessPoolExecutor(workers, mp_context=get_context("spawn"))
    try:
        jobs = [pool.submit(run_task, task, budget, tiktoken) for task in tasks]
        for job in as_completed(jobs):
            rows += job.result()
            on_done()
    finally:
        pool.shutdown(cancel_futures=True)  # after an error, skip the tasks not started yet
    order = {task.id: position for position, task in enumerate(tasks)}
    return sorted(rows, key=lambda row: order[row["task"]])


def compare(rows: Sequence[Row], earlier: Sequence[Row]) -> None:
    """Fail when codelamp got clearly worse than in an earlier run over the same tasks."""
    if {row["task"] for row in rows} != {row["task"] for row in earlier}:
        raise CodelampError("The earlier results cover other tasks, so they cannot be compared")
    now, before = averages(rows)["codelamp"], averages(earlier)["codelamp"]
    for name in ("files_named", "files_shown", "edit_named"):
        if now[name] < before[name] - _ALLOWED_DROP:
            raise CodelampError(f"{name} dropped from {before[name]:.1%} to {now[name]:.1%}")


def averages(rows: Sequence[Row]) -> dict[str, dict[str, float]]:
    """Average score per method, each task counting once."""
    by_method: dict[str, list[Row]] = {}
    for row in rows:
        by_method.setdefault(row["method"], []).append(row)
    return {
        method: {name: sum(row[name] for row in group) / len(group) for name in SCORES}
        for method, group in by_method.items()
    }

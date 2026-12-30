"""Runs Claude Code on the benchmark issues, with and without search, on the person's own plan.

The agent may only read. It names the files it would edit, and those are compared with the files
the real fix changed.
"""

import json
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
from collections import defaultdict
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Any

from codelamp.bench.data import BenchTask, extract
from codelamp.engine import Codelamp, CodelampError

Row = dict[str, Any]
Command = Callable[[Path], list[str]]
_READ_TOOLS = "Read,Grep,Glob"
_TIMEOUT = 240
_ATTEMPTS = 2
_MAX_ISSUE_CHARS = 6000
_RESAMPLES = 4000
MEASURES = ("tokens", "calls", "recall", "precision")
_PROMPT = """\
Find which existing source files must be edited to resolve this issue. Do not edit anything.\
{hint} End with one line: FILES: ["path", ...] using repository-relative paths, non-test source \
files only.

<issue>
{issue}
</issue>"""


@dataclass(frozen=True)
class Arm:
    """One setup to compare: Claude Code plus at most one MCP server."""

    name: str
    tool: str | None = None
    command: Command | None = field(default=None, compare=False)


NO_TOOL = Arm("no tool")
SEMBLE = Arm("semble", "search", lambda _: [str(Path(sys.executable).with_name("semble"))])
CODELAMP = Arm(
    "codelamp", "find_code", lambda root: [sys.executable, "-m", "codelamp", "mcp", str(root)]
)
ARMS = (NO_TOOL, SEMBLE, CODELAMP)


def run(
    tasks: Sequence[BenchTask],
    arms: Sequence[Arm],
    runs: int,
    model: str,
    workers: int,
    output: Path,
    on_done: Callable[[], None],
) -> list[Row]:
    """Run whatever is not in the output file yet, saving each result as it arrives."""
    if not shutil.which("claude"):
        raise CodelampError("The agent benchmark needs Claude Code installed and signed in.")
    rows = [json.loads(line) for line in output.read_text().splitlines()] if output.exists() else []
    if any(row["model"] != model for row in rows):
        raise CodelampError(f"{output} holds results from another model. Choose a new file.")
    finished = {(row["task"], row["arm"], row["run"]) for row in rows}
    lock = Lock()

    def one_task(task: BenchTask) -> None:
        jobs = [(arm, n) for n in range(runs) for arm in arms]
        todo = [(arm, n) for arm, n in jobs if (task.id, arm.name, n) not in finished]
        for _ in range(len(jobs) - len(todo)):
            on_done()
        if not todo:
            return
        with tempfile.TemporaryDirectory(prefix="codelamp-agent-") as folder:
            root = Path(folder).resolve() / "project"
            root.mkdir()
            extract(task.archive, root)
            with lock:  # indexing uses a lot of memory, so one at a time
                Codelamp(root)
            for arm, n in todo:
                row = {"task": task.id, "project": task.project, "arm": arm.name, "run": n}
                row |= {"model": model, **_ask(task, arm, root, model)}
                with lock, output.open("a") as file:
                    file.write(json.dumps(row) + "\n")
                    rows.append(row)
                on_done()

    with tempfile.TemporaryDirectory(prefix="codelamp-index-") as cache:
        before = os.environ.get("SEMBLE_CACHE_LOCATION")
        os.environ["SEMBLE_CACHE_LOCATION"] = cache  # both tools find a ready index here
        pool = ThreadPoolExecutor(workers)
        try:
            for job in [pool.submit(one_task, task) for task in tasks]:
                job.result()
        finally:
            pool.shutdown(cancel_futures=True)
            if before is None:
                del os.environ["SEMBLE_CACHE_LOCATION"]
            else:
                os.environ["SEMBLE_CACHE_LOCATION"] = before
    return rows


def _ask(task: BenchTask, arm: Arm, root: Path, model: str) -> Row:
    servers: dict[str, Any] = {}
    allowed = _READ_TOOLS
    hint = ""
    if arm.command:
        command, *arguments = arm.command(root)
        env = {"SEMBLE_CACHE_LOCATION": os.environ["SEMBLE_CACHE_LOCATION"]}
        servers["code"] = {"command": command, "args": arguments, "env": env, "alwaysLoad": True}
        allowed += f",mcp__code__{arm.tool}"
        hint = f" Start with the {arm.tool} tool."
    # No personal settings, no other MCP servers and no shell, so every arm differs only in search.
    call = ["claude", "-p", "--model", model, "--setting-sources", "", "--strict-mcp-config"]
    call += ["--mcp-config", json.dumps({"mcpServers": servers}), "--tools", _READ_TOOLS]
    call += ["--allowedTools", allowed, "--no-session-persistence"]
    call += ["--output-format", "stream-json", "--verbose"]
    prompt = _PROMPT.format(hint=hint, issue=task.issue[:_MAX_ISSUE_CHARS])
    problem = ""
    for _ in range(_ATTEMPTS):
        try:
            done = subprocess.run(
                call, input=prompt, cwd=root, capture_output=True, text=True, timeout=_TIMEOUT
            )
        except subprocess.TimeoutExpired:
            problem = f"no answer within {_TIMEOUT} s"
            continue
        events = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
        result = next((e for e in events if e.get("type") == "result"), None)
        if result is None or result.get("is_error"):
            problem = str((result or {}).get("result") or done.stderr or done.stdout)[-300:]
            continue
        return read_run(events, result, task.edited, arm, root)
    raise CodelampError(f"Claude Code failed on {task.id} ({arm.name}): {problem}")


def read_run(events: list[Row], result: Row, edited: frozenset[str], arm: Arm, root: Path) -> Row:
    """Score one finished run."""
    start = next(e for e in events if e.get("subtype") == "init")
    statuses = [server["status"] for server in start.get("mcp_servers", [])]
    if arm.command and (not statuses or "failed" in statuses):
        # Claude Code carries on without a broken server, which would spoil the comparison.
        raise CodelampError(f"The {arm.name} MCP server did not start")
    calls = [
        block["name"]
        for event in events
        if event.get("type") == "assistant"
        for block in event["message"]["content"]
        if block.get("type") == "tool_use"
    ]
    usage = result["usage"]
    named = parse_files(result.get("result") or "", root)
    right = len(named & edited)
    return {
        "tokens": sum(
            usage.get(kind) or 0
            for kind in (
                "input_tokens",
                "cache_read_input_tokens",
                "cache_creation_input_tokens",
                "output_tokens",
            )
        ),
        "calls": len(calls),
        "searches": sum(name.startswith("mcp__code__") for name in calls),
        "seconds": round(result.get("duration_ms", 0) / 1000, 1),
        "recall": right / len(edited) if edited else 1.0,
        "precision": right / len(named) if named else 0.0,
        "files": sorted(named),
    }


def parse_files(text: str, root: Path) -> set[str]:
    """The paths in the last FILES line of an answer."""
    found = re.findall(r"FILES:\W*?(\[.*?\])", text, re.DOTALL)
    if not found:
        return set()
    try:
        paths = json.loads(found[-1])
    except ValueError:
        return set()
    return {str(path).removeprefix(f"{root}/").removeprefix("./") for path in paths}


def per_task(rows: Sequence[Row]) -> dict[str, dict[str, dict[str, float]]]:
    """arm -> task -> measure, averaged over the runs of that task."""
    groups: dict[str, dict[str, list[Row]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        groups[row["arm"]][row["task"]].append(row)
    return {
        arm: {
            task: {m: statistics.fmean(r[m] for r in group) for m in (*MEASURES, "searches")}
            for task, group in tasks.items()
        }
        for arm, tasks in groups.items()
    }


def difference(
    ours: dict[str, dict[str, float]], theirs: dict[str, dict[str, float]], measure: str
) -> tuple[float, float, float]:
    """Average difference per task, with a 95% range from resampling the tasks."""
    gaps = [ours[task][measure] - theirs[task][measure] for task in ours.keys() & theirs.keys()]
    rng = random.Random(0)
    means = sorted(statistics.fmean(rng.choices(gaps, k=len(gaps))) for _ in range(_RESAMPLES))
    return (
        statistics.fmean(gaps),
        means[int(0.025 * _RESAMPLES)],
        means[int(0.975 * _RESAMPLES)],
    )

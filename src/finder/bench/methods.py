"""The ways of finding code that the benchmark compares."""

import json
import math
import shutil
import subprocess
from collections import Counter as Tally
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path

from semble.types import SearchResult

from finder.answer import read_lines
from finder.engine import Finder, FinderError
from finder.task import Task
from finder.tokens import Counter

_EXTENSIONS = (
    "py go js jsx ts tsx svelte vue java c h cpp hpp cc rs mjs cjs".split()  # noqa: SIM905
)
_FILES = 30
_CONTEXT_LINES = 15
_MATCHES_PER_FILE = 3
_SMALLEST_PIECE = 60  # tokens
_SHOWN_LINES = 3  # more lines than this count as showing a file's code

Hit = tuple[int, set[str]]  # line number, keywords on that line
FileHits = tuple[str, list[Hit]]


class Found:
    """What one method returned: lines shown per file, and files named."""

    def __init__(self, budget: int, count: Counter) -> None:
        self.budget = budget
        self.tokens = 0
        self.lines: dict[str, set[int]] = defaultdict(set)
        self.named: set[str] = set()
        self._count = count

    @property
    def shown(self) -> set[str]:
        return {path for path, lines in self.lines.items() if len(lines) > _SHOWN_LINES}

    def add(self, path: str, start: int, end: int, lines: list[str]) -> bool:
        """Add lines, cut to fit. False once the budget is full."""
        end = min(end, len(lines))
        size = self._count(f"{path}:{start}-{end}\n" + "\n".join(lines[start - 1 : end]) + "\n")
        room = self.budget - self.tokens
        if size > room:
            if room < _SMALLEST_PIECE:
                return False
            end = start + max(0, int((end - start + 1) * room / size) - 1)
            size = room
        self.tokens += size
        self.lines[path].update(range(start, end + 1))
        self.named.add(path)
        return self.tokens < self.budget - _SMALLEST_PIECE

    def name(self, path: str) -> bool:
        """Add only a file's path. False once the budget is full."""
        size = self._count(path + "\n")
        if self.tokens + size > self.budget:
            return False
        self.tokens += size
        self.named.add(path)
        return True


def grep(root: Path, keywords: Sequence[str]) -> list[FileHits]:
    """Files matching the task's keywords, those with the rarest keywords first."""
    if not shutil.which("rg"):
        raise FinderError("The benchmark compares against ripgrep. Install it so `rg` works.")
    if not keywords:
        return []
    command = ["rg", "--no-config", "--json", "-F", "-S", "--max-filesize", "1M"]
    command += ["--max-count", "40"]
    for extension in _EXTENSIONS:
        command += ["-g", f"*.{extension}"]
    for keyword in keywords:
        command += ["-e", keyword]
    output = subprocess.run(
        [*command, "."], cwd=root, capture_output=True, stdin=subprocess.DEVNULL, check=False
    )
    # 1 means no match. 2 can also mean that only some files were unreadable, which is fine.
    if output.returncode not in (0, 1) and not output.stdout:
        raise FinderError(f"ripgrep failed: {output.stderr.decode(errors='replace').strip()}")

    hits: dict[str, list[Hit]] = defaultdict(list)
    for line in output.stdout.splitlines():
        event = json.loads(line)
        if event["type"] != "match" or "text" not in event["data"]["path"]:
            continue
        data = event["data"]
        text = data["lines"].get("text", "").lower()
        words = {keyword for keyword in keywords if keyword.lower() in text}
        hits[data["path"]["text"].removeprefix("./")].append((data["line_number"], words))

    words_in = {path: set[str]().union(*(w for _, w in found)) for path, found in hits.items()}
    files_with = Tally(word for words in words_in.values() for word in words)
    score = {
        path: sum(math.log(1 + len(hits) / files_with[word]) for word in sorted(words))
        for path, words in words_in.items()
    }
    return sorted(hits.items(), key=lambda item: (-score[item[0]], item[0]))


def grep_then_read(root: Path, hits: list[FileHits], budget: int, count: Counter) -> Found:
    found = Found(budget, count)
    for path, _ in hits[:_FILES]:
        lines = read_lines(root, path)
        if not found.add(path, 1, len(lines), lines):
            break
    return found


def grep_nearby(root: Path, hits: list[FileHits], budget: int, count: Counter) -> Found:
    found = Found(budget, count)
    for path, matches in hits[:_FILES]:
        lines = read_lines(root, path)
        best = sorted(matches, key=lambda match: -len(match[1]))[:_MATCHES_PER_FILE]
        for number in sorted(number for number, _ in best):
            if number in found.lines[path]:
                continue
            start = max(1, number - _CONTEXT_LINES)
            if not found.add(path, start, number + _CONTEXT_LINES, lines):
                return found
    return found


def semble(root: Path, results: Sequence[SearchResult], budget: int, count: Counter) -> Found:
    found = Found(budget, count)
    for result in results:
        chunk = result.chunk
        lines = read_lines(root, chunk.file_path)
        if not found.add(chunk.file_path, chunk.start_line, chunk.end_line, lines):
            break
    return found


def paths_only(results: Sequence[SearchResult], budget: int, count: Counter) -> Found:
    found = Found(budget, count)
    for path in dict.fromkeys(result.chunk.file_path for result in results):
        if not found.name(path):
            break
    return found


def finder(engine: Finder, issue: str, budget: int, count: Counter) -> Found:
    """The product itself, scored on exactly what it returns."""
    answer = engine.find(issue, budget, count)
    found = Found(budget, count)
    found.tokens = answer.tokens
    for pick in answer.picks:
        found.lines[pick.path].update(range(pick.start, pick.end + 1))
        found.named.add(pick.path)
    for other in answer.others:
        found.lines[other.path].update(number for number, _ in other.signatures)
        found.named.add(other.path)
    return found


def run_all(root: Path, issue: str, budget: int, count: Counter) -> dict[str, Found]:
    """Every method on one issue, at the same budget."""
    task = Task.parse(issue)
    engine = Finder(root, cache=False)
    results = engine.index.search(task.text, top_k=200)
    hits = grep(root, task.keywords)
    return {
        "Grep, whole files": grep_then_read(root, hits, budget, count),
        "Grep, nearby lines": grep_nearby(root, hits, budget, count),
        "Semble": semble(root, results, budget, count),
        "finder": finder(engine, issue, budget, count),
        "File paths only": paths_only(results, budget, count),
    }

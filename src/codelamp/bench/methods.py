"""The ways of finding code that the benchmark compares."""

from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path

from semble.types import SearchResult

from codelamp.answer import read_lines
from codelamp.engine import Codelamp
from codelamp.grep import FileHits, grep
from codelamp.task import Task
from codelamp.tokens import Counter

_FILES = 30
_CONTEXT_LINES = 15
_MATCHES_PER_FILE = 3
_SMALLEST_PIECE = 60  # tokens
_SHOWN_LINES = 3  # more lines than this count as showing a file's code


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


def codelamp(engine: Codelamp, issue: str, budget: int, count: Counter) -> Found:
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
    engine = Codelamp(root, cache=False, fallback=False)
    results = engine.index.search(task.text, top_k=200)
    hits = grep(root, task.keywords)
    return {
        "Grep, whole files": grep_then_read(root, hits, budget, count),
        "Grep, nearby lines": grep_nearby(root, hits, budget, count),
        "Semble": semble(root, results, budget, count),
        "codelamp": codelamp(engine, issue, budget, count),
        "File paths only": paths_only(results, budget, count),
    }

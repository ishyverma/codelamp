"""The answer to a task, and the packing that keeps it inside the token budget."""

import re
from collections import Counter as Tally
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from codelamp.secrets import hide
from codelamp.tokens import Counter, count_tokens

MIN_BUDGET = 200
DEFAULT_CODE_SHARE = 0.8  # the rest is kept for listing other likely files
PIECES_PER_FILE = 2
_MIN_LINES = 3  # a shorter cut-off piece is not worth its heading
_MAX_SIGNATURES = 2
_MAX_SIGNATURE_CHARS = 90
_OTHERS_HEADING = "Other likely places, best first, code not shown:\n"
_SIGNATURE = re.compile(
    r"^\s*(?:export |default |public |private |protected |static |async |pub(?:\([^)]*\))? "
    r"|abstract |final |inline )*(?:def|class|func|function|fn|struct|enum|trait|impl|interface"
    r"|type|const \w+ = (?:async )?(?:\(|function))\b.*"
)


@dataclass(frozen=True)
class Candidate:
    """A ranked piece of a file, before the budget is applied."""

    path: str
    start: int
    end: int
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class Pick:
    """Code that made it into the answer."""

    path: str
    start: int
    end: int
    code: str
    reasons: tuple[str, ...]

    def render(self) -> str:
        why = f"  ({'; '.join(self.reasons)})" if self.reasons else ""
        return f"{self.path}:{self.start}-{self.end}{why}\n{self.code}\n\n"


@dataclass(frozen=True)
class Other:
    """A likely file listed without its code."""

    path: str
    start: int
    end: int
    signatures: tuple[tuple[int, str], ...] = ()

    def render(self) -> str:
        names = " | ".join(text for _, text in self.signatures)
        return f"{self.path}:{self.start}-{self.end}" + (f"  {names}\n" if names else "\n")


@dataclass(frozen=True)
class Answer:
    """Everything returned for one task."""

    max_tokens: int
    tokens: int = 0
    picks: tuple[Pick, ...] = ()
    others: tuple[Other, ...] = ()
    files_indexed: int = 0
    note: str = ""  # something the reader must know, such as a weaker search

    def render(self) -> str:
        """The exact text an agent receives."""
        if not self.picks and not self.others:
            return self.note + "Nothing in this project matched the task.\n"
        return self.note + _render(self.picks, self.others)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _render(picks: Sequence[Pick], others: Sequence[Other]) -> str:
    text = "".join(pick.render() for pick in picks)
    if others:
        text += _OTHERS_HEADING + "".join(other.render() for other in others)
    return text


def read_lines(root: Path, path: str) -> list[str]:
    """Lines of a project file, or nothing if it is unreadable or outside the project."""
    target = (root / path).resolve()
    if not target.is_relative_to(root):
        return []
    try:
        # Split on newlines only: splitlines() also breaks on form feeds and shifts line numbers.
        text = hide(target.read_bytes().decode("utf-8", errors="replace"))
    except OSError:
        return []
    lines = [line.removesuffix("\r") for line in text.split("\n")]
    return lines[:-1] if lines and not lines[-1] else lines


def pack(
    root: Path,
    candidates: Sequence[Candidate],
    max_tokens: int,
    count: Counter = count_tokens,
    code_share: float = DEFAULT_CODE_SHARE,
) -> tuple[list[Pick], list[Other]]:
    """Choose what fits: code for the best pieces, then names of further files.

    The rendered result never counts for more than max_tokens.
    """
    root = root.resolve()
    files: dict[str, list[str]] = {}
    shown: dict[str, set[int]] = {}
    per_file: Tally[str] = Tally()
    picks: list[Pick] = []
    room = int(max_tokens * code_share)

    for item in candidates:
        if per_file[item.path] >= PIECES_PER_FILE:
            continue
        lines = files.setdefault(item.path, read_lines(root, item.path))
        span = _unseen(item, len(lines), shown.setdefault(item.path, set()))
        if span is None:
            continue
        pick = _cut(item, lines, span, room, count)
        if pick is None:
            break
        picks.append(pick)
        per_file[item.path] += 1
        shown[item.path].update(range(pick.start, pick.end + 1))
        room -= count(pick.render())
        if pick.end < span[1]:  # had to be cut, so the code budget is used up
            break

    others: list[Other] = []
    listed = {pick.path for pick in picks}
    room = max_tokens - count(_render(picks, ()) + _OTHERS_HEADING)
    for item in candidates:
        if item.path in listed:
            continue
        lines = files.setdefault(item.path, read_lines(root, item.path))
        if not lines:
            continue
        other = Other(item.path, item.start, item.end, _signatures(lines, item))
        cost = count(other.render())
        if cost > room:
            break
        room -= cost
        listed.add(item.path)
        others.append(other)

    # A tokenizer can count joined text slightly higher than its parts, so check the real output.
    while (picks or others) and count(_render(picks, others)) > max_tokens:
        (others or picks).pop()
    return picks, others


def _unseen(item: Candidate, line_count: int, seen: set[int]) -> tuple[int, int] | None:
    """The first unbroken run of the piece's lines that has not been shown yet."""
    start, end = max(1, item.start), min(item.end, line_count)
    while start <= end and start in seen:
        start += 1
    stop = start
    while stop <= end and stop not in seen:
        stop += 1
    return (start, stop - 1) if stop > start else None


def _cut(
    item: Candidate, lines: list[str], span: tuple[int, int], room: int, count: Counter
) -> Pick | None:
    """The longest beginning of the piece that fits, or None if too little of it does."""
    start, end = span

    def upto(last: int) -> Pick:
        code = "\n".join(lines[start - 1 : last])
        return Pick(item.path, start, last, code, item.reasons)

    whole = upto(end)
    if count(whole.render()) <= room:
        return whole
    low, high = start - 1, end - 1
    while low < high:
        middle = (low + high + 1) // 2
        if count(upto(middle).render()) <= room:
            low = middle
        else:
            high = middle - 1
    return upto(low) if low - start + 1 >= _MIN_LINES else None


def _signatures(lines: list[str], item: Candidate) -> tuple[tuple[int, str], ...]:
    found = [
        (number, lines[number - 1].strip()[:_MAX_SIGNATURE_CHARS])
        for number in range(max(1, item.start), min(item.end, len(lines)) + 1)
        if _SIGNATURE.match(lines[number - 1])
    ]
    return tuple(found[:_MAX_SIGNATURES])

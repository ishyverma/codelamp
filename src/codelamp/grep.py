"""Keyword search with ripgrep: the benchmark's comparison, and the backup for semble."""

import json
import math
import shutil
import subprocess
from collections import Counter as Tally
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path

from codelamp.answer import Candidate
from codelamp.errors import CodelampError

_EXTENSIONS = (
    "py go js jsx ts tsx svelte vue java c h cpp hpp cc rs mjs cjs".split()  # noqa: SIM905
)
_AROUND = 15  # lines shown on each side of a match
_REASON_WORDS = 3

Hit = tuple[int, set[str]]  # line number, keywords on that line
FileHits = tuple[str, list[Hit]]


def grep(root: Path, keywords: Sequence[str]) -> list[FileHits]:
    """Files matching the task's keywords, those with the rarest keywords first."""
    if not shutil.which("rg"):
        raise CodelampError("This needs ripgrep. Install it so that `rg` works.")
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
        raise CodelampError(f"ripgrep failed: {output.stderr.decode(errors='replace').strip()}")

    hits: dict[str, list[Hit]] = defaultdict(list)
    for line in output.stdout.splitlines():
        event = json.loads(line)
        if event["type"] != "match" or "text" not in event["data"]["path"]:
            continue
        data = event["data"]
        text = data["lines"].get("text", "").lower()
        words = {keyword for keyword in keywords if keyword.lower() in text}
        path = data["path"]["text"].replace("\\", "/").removeprefix("./")
        hits[path].append((data["line_number"], words))

    words_in = {path: set[str]().union(*(w for _, w in found)) for path, found in hits.items()}
    files_with = Tally(word for words in words_in.values() for word in words)
    score = {
        path: sum(math.log(1 + len(hits) / files_with[word]) for word in sorted(words))
        for path, words in words_in.items()
    }
    return sorted(hits.items(), key=lambda item: (-score[item[0]], item[0]))


def candidates(root: Path, keywords: Sequence[str]) -> list[Candidate]:
    """One piece per matching file, around its line with the most keywords."""
    found: list[Candidate] = []
    for path, hits in grep(root, keywords):
        line, words = max(hits, key=lambda hit: len(hit[1]))
        why = "contains " + ", ".join([k for k in keywords if k in words][:_REASON_WORDS])
        found.append(Candidate(path, max(1, line - _AROUND), line + _AROUND, (why,)))
    return found

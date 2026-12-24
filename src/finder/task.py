"""Turns a bug report or question into the searches worth running."""

import re
from collections import Counter
from dataclasses import dataclass

_COMMON = frozenset(
    """
    the a an and or of to in is it for on with this that be as are not if when from at by was i we
    you can should would have has do does but so there will which what how using use used error
    issue bug expected actual version code file line test example following add new get set return
    value none true false import def class self print
    """.split()  # noqa: SIM905
)
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
_PATH = re.compile(r"[\w./-]+\.(?:py|go|js|jsx|ts|tsx|vue|svelte|java|c|h|cpp|rs|rb|php|swift)\b")
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_MAX_KEYWORDS = 15
_MAX_TITLE_CHARS = 200


def is_identifier(word: str) -> bool:
    """True for names that look like code, such as refreshToken or max_age."""
    return _shape(word) > 0


@dataclass(frozen=True)
class Task:
    """A task split into the parts that are useful for searching."""

    text: str
    title: str
    keywords: tuple[str, ...]
    paths: frozenset[str]

    @classmethod
    def parse(cls, raw: str) -> "Task":
        text = _COMMENT.sub(" ", raw).strip()
        words = _WORD.findall(text)
        counts = Counter(word for word in words if word.lower() not in _COMMON)
        first_seen: dict[str, int] = {}
        for position, word in enumerate(words):
            first_seen.setdefault(word, position)
        keywords = sorted(counts, key=lambda w: (-_shape(w), -counts[w], first_seen[w]))
        return cls(
            text=text,
            title=text.split("\n")[0][:_MAX_TITLE_CHARS],
            keywords=tuple(keywords[:_MAX_KEYWORDS]),
            paths=frozenset(_PATH.findall(text)),
        )

    def names_file(self, path: str) -> bool:
        """True when the task mentions this file, by full path or by name."""
        for mention in self.paths:
            tail = mention.lstrip("./")
            if tail and (path == tail or path.endswith("/" + tail)):
                return True
            if "/" in mention and mention.endswith("/" + path):  # absolute path in a stack trace
                return True
        return False


def _shape(word: str) -> int:
    """Score words that look like code above plain words."""
    return ("_" in word) + (word != word.lower() and word != word.capitalize())

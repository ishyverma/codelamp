"""Search over one project. Semble does the indexing and ranking."""

import logging
import os
import re
import shutil
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import platformdirs
from semble import SembleIndex
from semble.cache import (
    find_index_from_cache_folder,
    get_validated_cache,
    save_index_to_cache,
)
from semble.index.dense import load_model
from semble.index.file_walker import walk_files
from semble.index.files import get_extensions
from semble.types import Chunk, ContentType

from finder.answer import DEFAULT_CODE_SHARE, MIN_BUDGET, Answer, Candidate, pack
from finder.task import Task, is_identifier
from finder.tokens import Counter, count_tokens

_DEPTH = 80  # results taken from each search
_RANK_OFFSET = 60  # usual constant for reciprocal rank fusion
_KEYWORD_WEIGHT = 0.7
_NAMED_FILE_BOOST = 1.8
_REASON_DEPTH = 20  # how high a piece must rank for that ranking to count as a reason
_MAX_NAMES_IN_REASON = 3


class FinderError(Exception):
    """A problem the user can act on."""


def cache_dir() -> Path:
    """Where indexes and downloads are kept."""
    return Path(platformdirs.user_cache_dir("finder", appauthor=False))


class Finder:
    """Finds code in one project folder."""

    def __init__(self, root: str | Path, *, cache: bool = True) -> None:
        self.root = Path(root).expanduser().resolve()
        self._cache = cache
        if not self.root.is_dir():
            raise FinderError(f"Not a folder: {root}")
        # Semble reads its cache location from the environment. Keep ours apart from an installed
        # semble, because two versions sharing one cache keep rebuilding each other's indexes.
        os.environ.setdefault("SEMBLE_CACHE_LOCATION", str(cache_dir() / "indexes"))
        logging.getLogger("semble").setLevel(logging.ERROR)
        self._index = self._open()

    @property
    def index(self) -> SembleIndex:
        return self._index

    def refresh(self) -> None:
        """Pick up files changed since the index was made."""
        if get_validated_cache(str(self.root), None, [ContentType.CODE]) is None:
            self._index = self._open()

    def _open(self) -> SembleIndex:
        if not next(walk_files(self.root, extensions=get_extensions([ContentType.CODE])), None):
            raise FinderError(f"No code files found in {self.root}")
        try:
            load_model()
        except Exception as error:
            raise FinderError(
                "Could not load the search model. The first run needs an internet connection to"
                f" download it. ({type(error).__name__}: {error})"
            ) from error
        try:
            index = SembleIndex.from_path(self.root)
        except Exception:  # a cut-off file can fail to load in many ways
            stale = find_index_from_cache_folder(str(self.root))
            if not stale.exists():
                raise
            shutil.rmtree(stale)  # a damaged index only costs a rebuild
            index = SembleIndex.from_path(self.root)
        if self._cache:
            save_index_to_cache(index, str(self.root))
        return index

    def rank(self, raw_task: str) -> list[Candidate]:
        """Every likely piece of code, best first, with the reasons it was picked."""
        task = Task.parse(raw_task)
        if not task.text:
            return []
        searches: dict[str, float] = defaultdict(float)
        searches[task.text] += 1
        searches[task.title] += 1
        searches[" ".join(task.keywords)] += _KEYWORD_WEIGHT

        scores: dict[Chunk, float] = defaultdict(float)
        for query, weight in searches.items():
            for position, result in enumerate(self._index.search(query, top_k=_DEPTH)):
                scores[result.chunk] += weight / (_RANK_OFFSET + position)
        for chunk in scores:
            if task.names_file(chunk.file_path):
                scores[chunk] *= _NAMED_FILE_BOOST

        by_meaning = self._top(task.text, alpha=1.0)
        by_keyword = self._top(task.text, alpha=0.0)
        names = [word for word in task.keywords if is_identifier(word)]
        ordered = sorted(scores, key=lambda c: (-scores[c], c.file_path, c.start_line))
        return [
            Candidate(
                chunk.file_path,
                chunk.start_line,
                chunk.end_line,
                _reasons(task, chunk, names, chunk in by_meaning, chunk in by_keyword),
            )
            for chunk in ordered
        ]

    def _top(self, text: str, alpha: float) -> set[Chunk]:
        results = self._index.search(text, top_k=_REASON_DEPTH, alpha=alpha, rerank=False)
        return {result.chunk for result in results}

    def find(
        self,
        task: str,
        max_tokens: int = 4000,
        count: Counter = count_tokens,
        code_share: float = DEFAULT_CODE_SHARE,
    ) -> Answer:
        """The code that matters for a task. Never counts for more than max_tokens."""
        if max_tokens < MIN_BUDGET:
            raise FinderError(f"max_tokens must be at least {MIN_BUDGET}, got {max_tokens}")
        if not task.strip():
            raise FinderError("The task is empty")
        return self.fit(self.rank(task), max_tokens, count, code_share)

    def fit(
        self,
        ranked: Sequence[Candidate],
        max_tokens: int,
        count: Counter = count_tokens,
        code_share: float = DEFAULT_CODE_SHARE,
    ) -> Answer:
        """The best of an existing ranking that fits within max_tokens."""
        picks, others = pack(self.root, ranked, max_tokens, count, code_share)
        files = self._index.stats.indexed_files
        answer = Answer(max_tokens, 0, tuple(picks), tuple(others), files)
        return replace(answer, tokens=count(answer.render()))


def _reasons(
    task: Task, chunk: Chunk, names: list[str], meaning: bool, keyword: bool
) -> tuple[str, ...]:
    # Some piece always ranks first, even for nonsense, so a rank is never called a good match.
    reasons: list[str] = []
    if task.names_file(chunk.file_path):
        reasons.append("file named in the task")
    words = set(re.findall(r"\w+", chunk.content))
    if found := [name for name in names if name in words][:_MAX_NAMES_IN_REASON]:
        reasons.append("contains " + ", ".join(found))
    if meaning:
        reasons.append("ranked high by meaning")
    if keyword:
        reasons.append("ranked high by keywords")
    return tuple(reasons) or ("ranked lower by both searches",)

"""Search over one project. Semble does the indexing and ranking."""

import logging
import os
import re
import shutil
import tempfile
import time
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import replace
from pathlib import Path

import platformdirs
from semble import SembleIndex
from semble.cache import (
    find_index_from_cache_folder,
    get_validated_cache,
)
from semble.index.dense import load_model
from semble.index.file_walker import walk_files
from semble.index.files import get_extensions
from semble.types import Chunk, ContentType

from codelamp.answer import DEFAULT_CODE_SHARE, MIN_BUDGET, Answer, Candidate, pack
from codelamp.errors import CodelampError
from codelamp.grep import candidates as grep_candidates
from codelamp.task import Task, is_identifier
from codelamp.tokens import Counter, count_tokens

_log = logging.getLogger(__name__)
_DEPTH = 80  # results taken from each search
_RANK_OFFSET = 60  # usual constant for reciprocal rank fusion
_KEYWORD_WEIGHT = 0.7
_NAMED_FILE_BOOST = 1.8
_REASON_DEPTH = 20  # how high a piece must rank for that ranking to count as a reason
_MAX_NAMES_IN_REASON = 3
_RETRY_AFTER = 60  # seconds before trying a failed search engine again
_BACKUP_NOTE = (
    "Note: only a plain keyword search was possible, so relevant code may be missing."
    " `codelamp doctor` explains why.\n\n"
)


def cache_dir() -> Path:
    """Where indexes and downloads are kept."""
    return Path(platformdirs.user_cache_dir("codelamp", appauthor=False))


# Semble reads its cache location from the environment. Keep ours apart from an installed semble,
# because two versions sharing one cache keep rebuilding each other's indexes.
os.environ.setdefault("SEMBLE_CACHE_LOCATION", str(cache_dir() / "indexes"))


def _use_writable_cache() -> None:
    """Semble fails without a folder it can write to, so switch to a temporary one if needed."""
    try:
        folder = Path(os.environ["SEMBLE_CACHE_LOCATION"])
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=folder):
            pass
    except OSError as error:
        _log.warning("Using a temporary index: %s", error)
        os.environ["SEMBLE_CACHE_LOCATION"] = tempfile.mkdtemp(prefix="codelamp-index-")


class Codelamp:
    """Finds code in one project folder."""

    def __init__(self, root: str | Path, *, cache: bool = True, fallback: bool = True) -> None:
        """With fallback, a keyword search answers when the search engine cannot start."""
        self.root = Path(root).expanduser().resolve()
        self._cache = cache
        self._fallback = fallback and shutil.which("rg") is not None
        self._failed_at = 0.0
        if not self.root.is_dir():
            raise CodelampError(f"Not a folder: {root}")
        logging.getLogger("semble").setLevel(logging.ERROR)
        self._index: SembleIndex | None = None
        self._start()

    @property
    def index(self) -> SembleIndex:
        if self._index is None:
            raise CodelampError("The search engine is not running")
        return self._index

    @property
    def files(self) -> int:
        """How many files can be found."""
        if self._index is None:
            return sum(1 for _ in self._walk())
        return self._index.stats.indexed_files

    def _walk(self) -> Iterator[Path]:
        return walk_files(self.root, extensions=get_extensions([ContentType.CODE]))

    def _start(self) -> None:
        if next(self._walk(), None) is None:
            raise CodelampError(f"No code files found in {self.root}")
        try:
            self._index = self._open()
        except Exception:
            if not self._fallback:
                raise
            self._index = None
            self._failed_at = time.monotonic()

    def refresh(self) -> None:
        """Pick up files changed since the index was made."""
        if self._index is None:
            if time.monotonic() - self._failed_at > _RETRY_AFTER:
                self._start()
        elif get_validated_cache(str(self.root), None, [ContentType.CODE]) is None:
            self._start()

    def _open(self) -> SembleIndex:
        try:
            load_model()
        except Exception as error:
            raise CodelampError(
                "Could not load the search model. The first run needs an internet connection to"
                f" download it. ({type(error).__name__}: {error})"
            ) from error
        _use_writable_cache()
        try:
            index = SembleIndex.from_path(self.root)
        except Exception:  # a cut-off file can fail to load in many ways
            stale = find_index_from_cache_folder(str(self.root))
            if not stale.exists():
                raise
            shutil.rmtree(stale)  # a damaged index only costs a rebuild
            index = SembleIndex.from_path(self.root)
        if self._cache:
            self._save(index)
        return index

    def _save(self, index: SembleIndex) -> None:
        """Write next to the old index and swap, so a reader never sees half of one."""
        if index.loaded_from_disk:
            return
        target = find_index_from_cache_folder(str(self.root))
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=target.parent, prefix="new-") as folder:
                fresh = Path(folder) / "index"
                index.save(fresh)
                shutil.rmtree(target, ignore_errors=True)
                fresh.replace(target)
        except OSError as error:  # a full or read-only disk only makes the next start slower
            _log.warning("Could not save the index: %s", error)

    def rank(self, raw_task: str) -> list[Candidate]:
        """Every likely piece of code, best first, with the reasons it was picked."""
        task = Task.parse(raw_task)
        if not task.text:
            return []
        if self._index is None:
            return grep_candidates(self.root, task.keywords)
        searches: dict[str, float] = defaultdict(float)
        searches[task.text] += 1
        searches[task.title] += 1
        searches[" ".join(task.keywords)] += _KEYWORD_WEIGHT

        scores: dict[Chunk, float] = defaultdict(float)
        for query, weight in searches.items():
            for position, result in enumerate(self.index.search(query, top_k=_DEPTH)):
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
        results = self.index.search(text, top_k=_REASON_DEPTH, alpha=alpha, rerank=False)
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
            raise CodelampError(f"max_tokens must be at least {MIN_BUDGET}, got {max_tokens}")
        if not task.strip():
            raise CodelampError("The task is empty")
        return self.fit(self.rank(task), max_tokens, count, code_share)

    def fit(
        self,
        ranked: Sequence[Candidate],
        max_tokens: int,
        count: Counter = count_tokens,
        code_share: float = DEFAULT_CODE_SHARE,
    ) -> Answer:
        """The best of an existing ranking that fits within max_tokens."""
        note = _BACKUP_NOTE if self._index is None else ""
        room = max_tokens - (count(note) if note else 0)
        picks, others = pack(self.root, ranked, room, count, code_share)
        answer = Answer(max_tokens, 0, tuple(picks), tuple(others), self.files, note)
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

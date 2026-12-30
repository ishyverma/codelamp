"""The benchmark tasks and the projects they come from."""

import csv
import json
import re
import shutil
import tarfile
import urllib.request
from collections import defaultdict
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from codelamp.engine import CodelampError, cache_dir

_REVISION = "c2855792b006af41c67202d33883fb9d46362853"
_DATASET = (
    "https://huggingface.co/datasets/Contextbench/ContextBench/resolve/"
    f"{_REVISION}/data/contextbench_verified.parquet"
)
_TASKS = Path(__file__).with_name("tasks.csv")
_COLUMNS = [
    "instance_id",
    "repo",
    "repo_url",
    "language",
    "base_commit",
    "gold_context",
    "patch",
    "problem_statement",
]
_MAX_FILE_BYTES = 1_000_000  # the size above which every method skips a file
_DOWNLOADS = 8


@dataclass(frozen=True)
class BenchTask:
    """One issue, with the lines people marked as needed to solve it."""

    id: str
    split: str
    project: str
    language: str
    archive_url: str
    issue: str
    gold: dict[str, frozenset[int]]
    edited: frozenset[str]

    @property
    def archive(self) -> Path:
        name = re.sub(r"[^A-Za-z0-9.-]+", "_", self.archive_url.split("github.com/")[1])
        return _folder() / f"{name}.tar.gz"


def _folder() -> Path:
    return cache_dir() / "bench"


def load_tasks(split: str = "all") -> list[BenchTask]:
    """The fixed task list, joined with the labels from ContextBench."""
    try:
        import pyarrow.parquet as parquet
    except ImportError as error:
        raise CodelampError(
            "The benchmark needs extra packages. Install codelamp with its [bench] extra."
        ) from error

    dataset = _folder() / f"contextbench-{_REVISION[:12]}.parquet"
    if not dataset.exists():
        _download(_DATASET, dataset)
    with _TASKS.open(newline="") as file:
        wanted = {row["instance_id"]: row["split"] for row in csv.DictReader(file)}
    records = {
        row["instance_id"]: row
        for row in parquet.read_table(dataset, columns=_COLUMNS).to_pylist()
        if row["instance_id"] in wanted
    }
    if missing := wanted.keys() - records.keys():
        raise CodelampError(f"{len(missing)} benchmark tasks are missing from the dataset")
    return [_task(records[id_], which) for id_, which in wanted.items() if split in ("all", which)]


def _task(row: dict[str, str], split: str) -> BenchTask:
    gold: dict[str, set[int]] = defaultdict(set)
    for span in json.loads(row["gold_context"]):
        lines = range(span["start_line"], span["end_line"] + 1)
        gold[span["file"].removeprefix("./")].update(lines)
    slug = row["repo_url"].removeprefix("https://github.com/").removesuffix(".git")
    return BenchTask(
        id=row["instance_id"],
        split=split,
        project=row["repo"],
        language=row["language"],
        archive_url=f"https://codeload.github.com/{slug}/tar.gz/{row['base_commit']}",
        issue=row["problem_statement"],
        gold={path: frozenset(lines) for path, lines in gold.items()},
        edited=frozenset(re.findall(r"^--- a/(\S+)", row["patch"], re.MULTILINE)),
    )


def fetch(tasks: Iterable[BenchTask], on_done: Callable[[], None]) -> None:
    """Download the project archives that are not on disk yet."""

    def one(task: BenchTask) -> None:
        if not task.archive.exists():
            _download(task.archive_url, task.archive)
        on_done()

    with ThreadPoolExecutor(_DOWNLOADS) as pool:
        list(pool.map(one, tasks))


def _download(url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    try:
        with urllib.request.urlopen(url, timeout=60) as response, partial.open("wb") as file:
            shutil.copyfileobj(response, file)
    except OSError as error:
        partial.unlink(missing_ok=True)
        raise CodelampError(f"Could not download {url} ({error})") from error
    partial.replace(target)


def extract(archive: Path, target: Path) -> None:
    """Unpack regular files only, without the top folder. The archives are not trusted."""
    with tarfile.open(archive) as tar:
        for member in tar:
            _, _, inner = member.name.partition("/")
            if not member.isfile() or not inner or member.size > _MAX_FILE_BYTES:
                continue
            member.name = inner
            tar.extract(member, target, filter="data")

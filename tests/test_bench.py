import contextlib
import csv
import io
import tarfile
import time
from dataclasses import replace
from pathlib import Path

import pytest

from codelamp.bench import data
from codelamp.bench.data import BenchTask, extract
from codelamp.bench.methods import Found, run_all
from codelamp.bench.run import averages, run, score
from codelamp.tokens import count_tokens


def make_task() -> BenchTask:
    gold = {"a.py": frozenset(range(1, 11)), "b.py": frozenset(range(1, 11))}
    return BenchTask("t", "tune", "p", "python", "", "issue", gold, frozenset({"b.py"}))


def test_naming_a_file_is_not_showing_it() -> None:
    found = Found(1000, count_tokens)
    found.add("a.py", 1, 5, ["x"] * 20)
    found.name("b.py")
    scores = score(make_task(), found)
    assert scores["files_named"] == 1
    assert scores["files_shown"] == 0.5
    assert scores["lines_shown"] == 0.25
    assert scores["edit_named"] == 1


def test_found_stops_at_the_budget() -> None:
    found = Found(100, count_tokens)
    assert not found.add("a.py", 1, 500, ["some code here"] * 500)
    assert found.tokens <= 100
    assert max(found.lines["a.py"]) < 20


def test_averages_count_each_task_once() -> None:
    zero = dict.fromkeys(("files_named", "files_shown", "lines_shown", "edit_named", "tokens"), 0.0)
    rows = [{"method": "m", **zero}, {"method": "m", **zero, "files_named": 1.0}]
    assert averages(rows)["m"]["files_named"] == 0.5


def test_all_methods_run_within_budget(project: Path) -> None:
    found = run_all(project, "refreshToken is ignored after login", 500, count_tokens)
    assert len(found) == 5
    for method, result in found.items():
        assert "auth/session.py" in result.named, method
        assert result.tokens <= 500, method


def test_task_list_is_fixed_and_split_by_project() -> None:
    with data._TASKS.open(newline="") as file:  # pyright: ignore[reportPrivateUsage]
        rows = list(csv.DictReader(file))
    assert len(rows) == len({row["instance_id"] for row in rows}) == 92
    assert {row["split"] for row in rows} == {"tune", "report"}


@pytest.mark.parametrize("name", ["top/../../escape.py", "top//etc/escape.py"])
def test_archives_cannot_write_outside_the_folder(tmp_path: Path, name: str) -> None:
    archive = tmp_path / "bad.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        member = tarfile.TarInfo(name)
        member.size = 1
        tar.addfile(member, io.BytesIO(b"x"))
    target = tmp_path / "in" / "side"
    target.mkdir(parents=True)
    with contextlib.suppress(tarfile.FilterError):
        extract(archive, target)
    assert [path for path in tmp_path.rglob("escape.py") if target not in path.parents] == []


def test_first_error_stops_the_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("codelamp.bench.data.cache_dir", lambda: tmp_path)
    missing = [replace(make_task(), archive_url=f"https://github.com/a/{n}") for n in range(300)]
    done: list[None] = []
    started = time.monotonic()
    with pytest.raises(FileNotFoundError):
        run(missing, 500, 1, lambda: done.append(None))
    assert not done
    assert time.monotonic() - started < 20

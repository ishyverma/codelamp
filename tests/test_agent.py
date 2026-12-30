import json
from pathlib import Path
from typing import Any

import pytest

from codelamp import CodelampError
from codelamp.bench import agent
from codelamp.bench.agent import CODELAMP, NO_TOOL, difference, parse_files, per_task, read_run

ROOT = Path("/work/project")


def _events(status: str = "connected") -> list[dict[str, Any]]:
    search = {"type": "tool_use", "name": "mcp__code__find_code"}
    read = {"type": "tool_use", "name": "Read"}
    return [
        {"type": "system", "subtype": "init", "mcp_servers": [{"name": "code", "status": status}]},
        {"type": "assistant", "message": {"content": [search]}},
        {"type": "assistant", "message": {"content": [{"type": "text"}, read]}},
    ]


RESULT = {
    "result": 'Two files.\nFILES: ["src/a.py", "/work/project/src/b.py"]',
    "usage": {"input_tokens": 10, "cache_read_input_tokens": 100, "output_tokens": 5},
    "duration_ms": 1500,
}


def test_scores_a_run() -> None:
    row = read_run(_events(), RESULT, frozenset({"src/a.py", "src/c.py"}), CODELAMP, ROOT)
    assert row["tokens"] == 115
    assert row["calls"] == 2
    assert row["searches"] == 1
    assert row["recall"] == 0.5
    assert row["precision"] == 0.5


def test_a_broken_server_stops_the_benchmark() -> None:
    with pytest.raises(CodelampError, match="did not start"):
        read_run(_events("failed"), RESULT, frozenset(), CODELAMP, ROOT)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('FILES: ["./a.py"]', {"a.py"}),
        ('**FILES:** ["a.py"]', {"a.py"}),
        ('FILES: ["old.py"]\nOn reflection:\nFILES: ["new.py"]', {"new.py"}),
        ("FILES: [broken]", set()),
        ("I could not find it", set()),
    ],
)
def test_reads_the_named_files(text: str, expected: set[str]) -> None:
    assert parse_files(text, ROOT) == expected


def test_runs_of_one_task_are_averaged_first() -> None:
    base = {"task": "t", "arm": "codelamp", "recall": 1, "precision": 1, "calls": 1, "searches": 1}
    scores = per_task([{**base, "tokens": 100}, {**base, "tokens": 300}])
    assert scores["codelamp"]["t"]["tokens"] == 200


def test_difference_pairs_tasks() -> None:
    ours = {str(n): {"tokens": 90.0} for n in range(20)}
    theirs = {str(n): {"tokens": 100.0} for n in range(20)}
    assert difference(ours, theirs, "tokens") == (-10, -10, -10)


def test_resumes_from_saved_results(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.test_bench import make_task

    task = make_task()
    output = tmp_path / "runs.jsonl"
    saved = {"task": task.id, "arm": NO_TOOL.name, "run": 0, "model": "haiku"}
    output.write_text(json.dumps(saved) + "\n")
    monkeypatch.setattr(agent.shutil, "which", lambda _: "claude")
    done: list[None] = []
    rows = agent.run([task], [NO_TOOL], 1, "haiku", 1, output, lambda: done.append(None))
    assert rows == [saved]
    assert len(done) == 1
    with pytest.raises(CodelampError, match="another model"):
        agent.run([task], [NO_TOOL], 1, "sonnet", 1, output, lambda: None)

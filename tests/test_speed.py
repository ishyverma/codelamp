"""Speed limits from the plan, on a generated project of 600 files."""

import time
from collections.abc import Callable
from pathlib import Path

import pytest

from codelamp import Codelamp

WARM_SEARCH = 0.3  # seconds
AFTER_ONE_EDIT = 1.0


@pytest.fixture
def large(tmp_path: Path) -> Path:
    root = tmp_path / "large"
    for n in range(600):
        folder = root / f"part_{n % 20}"
        folder.mkdir(parents=True, exist_ok=True)
        functions = [
            f"def handle_{n}_{k}(request, store):\n"
            f'    """Handle step {k} of job {n}."""\n'
            f"    record = store.load({n}, request.key)\n"
            f"    return record.apply(step={k})\n"
            for k in range(8)
        ]
        (folder / f"module_{n}.py").write_text("\n\n".join(functions))
    return root


def fastest(action: Callable[[], object], tries: int = 3) -> float:
    """The best of a few tries, so a busy machine does not fail the test."""
    times: list[float] = []
    for _ in range(tries):
        start = time.perf_counter()
        action()
        times.append(time.perf_counter() - start)
    return min(times)


def test_search_and_edits_are_fast(large: Path) -> None:
    engine = Codelamp(large)
    assert fastest(lambda: engine.find("job 17 loads the wrong record")) < WARM_SEARCH

    edits = iter(range(100))

    def edit_and_search() -> None:
        name = f"brand_new_{next(edits)}"
        (large / "part_1/module_1.py").write_text(f"def {name}(jar):\n    jar.clear()\n")
        engine.refresh()
        assert engine.find(name).picks[0].path == "part_1/module_1.py"

    assert fastest(edit_and_search) < AFTER_ONE_EDIT

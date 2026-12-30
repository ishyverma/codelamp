"""Packing, checked on its own with random files, rankings and budgets."""

import math
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from codelamp.answer import MIN_BUDGET, Answer, Candidate, pack, read_lines
from codelamp.tokens import Counter, count_tokens

_FILES = st.dictionaries(
    st.sampled_from([f"src/module_{n}.py" for n in range(12)]),
    st.lists(
        st.text(st.characters(codec="utf-8", exclude_characters="\n\r"), max_size=90), max_size=60
    ),
    min_size=1,
)


def _joined_costs_more(text: str) -> int:
    """A counter where joined text costs more than its parts, as real tokenizers can."""
    return math.ceil(len(text) / 3) + len(text) // 400


@settings(max_examples=150, deadline=None)
@given(
    files=_FILES,
    spans=st.lists(st.tuples(st.integers(0, 11), st.integers(1, 70), st.integers(0, 60))),
    budget=st.integers(MIN_BUDGET, 3000),
    count=st.sampled_from([count_tokens, _joined_costs_more]),
)
def test_never_exceeds_the_budget(
    files: dict[str, list[str]],
    spans: list[tuple[int, int, int]],
    budget: int,
    count: Counter,
) -> None:
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "src").mkdir()
        for path, lines in files.items():
            (root / path).write_text("\n".join(lines), encoding="utf-8", newline="")
        ranked = [
            Candidate(f"src/module_{n}.py", start, start + length, ("ranked high by meaning",))
            for n, start, length in spans
        ]
        picks, others = pack(root, ranked, budget, count)
        text = Answer(budget, 0, tuple(picks), tuple(others)).render()
        assert count(text) <= budget
        for pick in picks:
            source = read_lines(root.resolve(), pick.path)
            assert pick.code.split("\n") == source[pick.start - 1 : pick.end]
        shown = [(pick.path, n) for pick in picks for n in range(pick.start, pick.end + 1)]
        assert len(shown) == len(set(shown)), "a line was sent twice"
        assert not {pick.path for pick in picks} & {other.path for other in others}


def test_long_piece_is_cut_at_a_line(tmp_path: Path) -> None:
    (tmp_path / "long.py").write_text("\n".join(f"value_{n} = {n}" for n in range(500)))
    picks, _ = pack(tmp_path, [Candidate("long.py", 1, 500)], 400)
    assert len(picks) == 1
    assert picks[0].start == 1
    assert 3 <= picks[0].end < 500


def test_line_numbers_ignore_form_feeds(tmp_path: Path) -> None:
    (tmp_path / "old.c").write_bytes(b"int a;\x0c\r\nint b;\r\n")
    assert read_lines(tmp_path.resolve(), "old.c") == ["int a;\x0c", "int b;"]


@pytest.mark.parametrize("path", ["../secret.txt", "link.txt"])
def test_never_reads_outside_the_project(tmp_path: Path, path: str) -> None:
    (tmp_path / "secret.txt").write_text("password")
    root = tmp_path / "project"
    root.mkdir()
    (root / "link.txt").symlink_to(tmp_path / "secret.txt")
    assert read_lines(root.resolve(), path) == []

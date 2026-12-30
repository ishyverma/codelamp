from pathlib import Path

import pytest

from finder import Finder, FinderError
from finder.tokens import count_tokens

TASK = "Login fails after the token expires, refreshToken seems to be ignored"


def test_finds_the_code_for_a_bug_report(project: Path) -> None:
    answer = Finder(project).find(TASK)
    assert {pick.path for pick in answer.picks[:2]} == {"auth/session.py", "auth/middleware.py"}
    assert any("contains refreshToken" in pick.reasons for pick in answer.picks)
    assert all(pick.reasons for pick in answer.picks)


def test_code_matches_the_file_at_the_given_lines(project: Path) -> None:
    for pick in Finder(project).find(TASK).picks:
        lines = (project / pick.path).read_text().split("\n")
        assert pick.code == "\n".join(lines[pick.start - 1 : pick.end])


def test_reported_tokens_are_those_of_the_text(project: Path) -> None:
    answer = Finder(project).find(TASK, max_tokens=300)
    assert answer.tokens == count_tokens(answer.render()) <= 300


def test_named_file_comes_first(project: Path) -> None:
    answer = Finder(project).find("Something is wrong in charts/bars.py after login")
    assert answer.picks[0].path == "charts/bars.py"
    assert "file named in the task" in answer.picks[0].reasons


def test_sees_edits_new_files_and_deletions(project: Path) -> None:
    Finder(project)
    (project / "charts/bars.py").unlink()
    (project / "auth/logout.py").write_text(
        "def purge_cookies(jar):\n    jar.clear()\n    return jar\n"
    )
    session = project / "auth/session.py"
    session.write_text(session.read_text().replace("issue_token", "mint_credential"))
    engine = Finder(project)
    assert "def purge_cookies" in engine.find("purge_cookies").render()
    text = engine.find("mint_credential").render()
    assert "mint_credential" in text
    assert "issue_token" not in text
    assert "bars.py" not in engine.find("draw bar chart").render()


def test_uses_the_saved_index(project: Path) -> None:
    assert not Finder(project).index.loaded_from_disk
    assert Finder(project).index.loaded_from_disk


@pytest.mark.parametrize("damage", [b"", b"not an index"])
def test_rebuilds_a_damaged_index(project: Path, own_cache: Path, damage: bytes) -> None:
    Finder(project)
    saved = [path for path in own_cache.glob("*/index/**/*") if path.is_file()]
    assert saved
    for path in saved:
        if path.name != "metadata.json":
            path.write_bytes(damage)
    assert Finder(project).find(TASK).picks


def test_project_without_code(tmp_path: Path) -> None:
    (tmp_path / "notes.md").write_text("no code here")
    with pytest.raises(FinderError, match="No code files"):
        Finder(tmp_path)


def test_explains_a_failed_model_download(
    project: Path, monkeypatch: pytest.MonkeyPatch, own_cache: Path
) -> None:
    Finder(project)

    def offline() -> None:
        raise ConnectionError("no network")

    monkeypatch.setattr("finder.engine.load_model", offline)
    with pytest.raises(FinderError, match="internet connection"):
        Finder(project)
    assert list(own_cache.glob("*/index")), "a network problem must not delete the index"


def test_rejects_bad_input(project: Path) -> None:
    with pytest.raises(FinderError, match="Not a folder"):
        Finder(project / "missing")
    with pytest.raises(FinderError, match="at least"):
        Finder(project).find(TASK, max_tokens=10)
    with pytest.raises(FinderError, match="empty"):
        Finder(project).find("  \n ")


def test_a_rank_is_not_called_a_match(project: Path) -> None:
    for item in Finder(project).rank("zzqqx"):
        assert all(reason.startswith("ranked ") for reason in item.reasons)

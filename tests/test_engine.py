import shutil
from pathlib import Path

import pytest

from codelamp import Codelamp, CodelampError
from codelamp.tokens import count_tokens

TASK = "Login fails after the token expires, refreshToken seems to be ignored"


def test_finds_the_code_for_a_bug_report(project: Path) -> None:
    answer = Codelamp(project).find(TASK)
    assert {pick.path for pick in answer.picks[:2]} == {"auth/session.py", "auth/middleware.py"}
    assert any("contains refreshToken" in pick.reasons for pick in answer.picks)
    assert all(pick.reasons for pick in answer.picks)


def test_code_matches_the_file_at_the_given_lines(project: Path) -> None:
    for pick in Codelamp(project).find(TASK).picks:
        lines = (project / pick.path).read_text().split("\n")
        assert pick.code == "\n".join(lines[pick.start - 1 : pick.end])


def test_reported_tokens_are_those_of_the_text(project: Path) -> None:
    answer = Codelamp(project).find(TASK, max_tokens=300)
    assert answer.tokens == count_tokens(answer.render()) <= 300


def test_named_file_comes_first(project: Path) -> None:
    answer = Codelamp(project).find("Something is wrong in charts/bars.py after login")
    assert answer.picks[0].path == "charts/bars.py"
    assert "file named in the task" in answer.picks[0].reasons


def test_sees_edits_new_files_and_deletions(project: Path) -> None:
    Codelamp(project)
    (project / "charts/bars.py").unlink()
    (project / "auth/logout.py").write_text(
        "def purge_cookies(jar):\n    jar.clear()\n    return jar\n"
    )
    session = project / "auth/session.py"
    session.write_text(session.read_text().replace("issue_token", "mint_credential"))
    engine = Codelamp(project)
    assert "def purge_cookies" in engine.find("purge_cookies").render()
    text = engine.find("mint_credential").render()
    assert "mint_credential" in text
    assert "issue_token" not in text
    assert "bars.py" not in engine.find("draw bar chart").render()


def test_uses_the_saved_index(project: Path) -> None:
    assert not Codelamp(project).index.loaded_from_disk
    assert Codelamp(project).index.loaded_from_disk


@pytest.mark.parametrize("damage", [b"", b"not an index"])
def test_rebuilds_a_damaged_index(project: Path, own_cache: Path, damage: bytes) -> None:
    Codelamp(project)
    saved = [path for path in own_cache.glob("*/index/**/*") if path.is_file()]
    assert saved
    for path in saved:
        if path.name != "metadata.json":
            path.write_bytes(damage)
    assert Codelamp(project).find(TASK).picks


def test_project_without_code(tmp_path: Path) -> None:
    (tmp_path / "notes.md").write_text("no code here")
    with pytest.raises(CodelampError, match="No code files"):
        Codelamp(tmp_path)


def test_explains_a_failed_model_download(
    project: Path, monkeypatch: pytest.MonkeyPatch, own_cache: Path
) -> None:
    Codelamp(project)

    def offline() -> None:
        raise ConnectionError("no network")

    monkeypatch.setattr("codelamp.engine.load_model", offline)
    with pytest.raises(CodelampError, match="internet connection"):
        Codelamp(project, fallback=False)
    assert list(own_cache.glob("*/index")), "a network problem must not delete the index"


def test_rejects_bad_input(project: Path) -> None:
    with pytest.raises(CodelampError, match="Not a folder"):
        Codelamp(project / "missing")
    with pytest.raises(CodelampError, match="at least"):
        Codelamp(project).find(TASK, max_tokens=10)
    with pytest.raises(CodelampError, match="empty"):
        Codelamp(project).find("  \n ")


def test_a_rank_is_not_called_a_match(project: Path) -> None:
    for item in Codelamp(project).rank("zzqqx"):
        assert all(reason.startswith("ranked ") for reason in item.reasons)


@pytest.mark.skipif(not shutil.which("rg"), reason="needs ripgrep")
@pytest.mark.parametrize("limit", [300, 400, 4000])
def test_answers_with_keywords_when_the_model_is_missing(
    project: Path, monkeypatch: pytest.MonkeyPatch, limit: int
) -> None:
    def offline() -> None:
        raise ConnectionError("no network")

    monkeypatch.setattr("codelamp.engine.load_model", offline)
    engine = Codelamp(project)
    answer = engine.find("refreshToken is ignored", limit)
    assert "auth/session.py" in answer.render()
    assert answer.render().startswith("Note: only a plain keyword search")
    assert count_tokens(answer.render()) == answer.tokens <= limit

    monkeypatch.undo()
    monkeypatch.setattr("codelamp.engine._RETRY_AFTER", 0)
    engine.refresh()
    assert not engine.find("refreshToken is ignored", limit).note


def test_works_when_the_index_cannot_be_saved(
    project: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    blocked = tmp_path / "a-file"
    blocked.write_text("")
    monkeypatch.setenv("SEMBLE_CACHE_LOCATION", str(blocked / "cache"))
    answer = Codelamp(project).find(TASK)
    assert answer.picks
    assert not answer.note

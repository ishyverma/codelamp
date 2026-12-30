"""Setup, the checks and removal, with a stand-in for Claude Code."""

import json
import os
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from codelamp.cli import app
from codelamp.setup import check

run = CliRunner().invoke


@pytest.fixture
def claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake `claude` that writes down how it was called."""
    if os.name == "nt":
        pytest.skip("the stand-in is a shell script")
    folder, log = tmp_path / "bin", tmp_path / "calls.jsonl"
    folder.mkdir()
    script = folder / "claude"
    script.write_text(
        f"#!{sys.executable}\nimport json, os, sys\n"
        f"open({str(log)!r}, 'a').write(json.dumps([os.getcwd(), *sys.argv[1:]]) + '\\n')\n"
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    return log


def calls(log: Path) -> list[list[str]]:
    return [json.loads(line) for line in log.read_text().splitlines()]


def test_every_check_passes_on_a_working_install(project: Path) -> None:
    results = list(check(project))
    assert False not in [works for works, _ in results]
    assert "answered a real question" in results[-1][1]


def test_setup_connects_a_server_that_starts_from_anywhere(project: Path, claude: Path) -> None:
    result = run(app, ["setup", str(project)])
    assert result.exit_code == 0, result.stderr
    folder, *arguments = calls(claude)[-1]
    assert Path(folder) == project.resolve()
    assert arguments[:5] == ["mcp", "add", "--scope", "local", "codelamp"]
    command = arguments[arguments.index("--") + 1 :]
    assert Path(command[0]).is_absolute()
    assert command[-2:] == ["mcp", str(project.resolve())]


def test_setup_connects_nothing_when_a_check_fails(tmp_path: Path, claude: Path) -> None:
    result = run(app, ["setup", str(tmp_path / "gone")])
    assert result.exit_code == 1
    assert "Not a folder" in result.stderr
    assert not claude.exists()


def test_remove_undoes_setup(project: Path, own_cache: Path, claude: Path) -> None:
    run(app, ["search", "refreshToken", str(project)])
    assert any(own_cache.iterdir())
    assert "the index" in run(app, ["remove", str(project)]).stderr
    assert calls(claude)[-1][1:3] == ["mcp", "remove"]
    assert not list(own_cache.rglob("metadata*"))
    assert (project / "auth/session.py").exists()


def test_version() -> None:
    assert run(app, ["--version"]).stdout.strip()

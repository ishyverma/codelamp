import json
from pathlib import Path

from typer.testing import CliRunner

from codelamp.cli import app

run = CliRunner().invoke


def test_search_prints_code(project: Path) -> None:
    result = run(app, ["search", "refreshToken", str(project)])
    assert result.exit_code == 0
    assert "def refreshToken(session):" in result.stdout


def test_search_json(project: Path) -> None:
    result = run(app, ["search", "refreshToken", str(project), "--json", "--max-tokens", "500"])
    answer = json.loads(result.stdout)
    assert answer["tokens"] <= 500
    assert answer["picks"][0]["reasons"]


def test_search_explains_a_missing_folder(tmp_path: Path) -> None:
    result = run(app, ["search", "x", str(tmp_path / "gone")])
    assert result.exit_code == 1
    assert "Not a folder" in result.stderr
    assert "Traceback" not in result.output

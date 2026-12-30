"""Keys in a project must never come out, and ordinary code must not change."""

import json
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from codelamp import Codelamp
from codelamp.secrets import HIDDEN, hide

# Built from parts, so scanners do not mistake this file for a leak.
KEYS = [
    "AKIA" + "IOSFODNN7EXAMPLE",
    "ghp_" + "a1B2" * 9,
    "github_pat_" + "a1B2_" * 12,
    "sk-ant-" + "api03-" + "x9Y8" * 8,
    "sk-proj-" + "x9Y8" * 8,
    "sk_live_" + "a1B2" * 6,
    "AIza" + "a1B2c" * 7,
    "xoxb-" + "1234567890-abcdef",
    "npm_" + "a1B2" * 9,
    "hf_" + "a1B2" * 9,
]


@pytest.mark.parametrize("key", KEYS)
def test_hides_known_keys(key: str) -> None:
    assert hide(f'KEY = "{key}"  # do not share') == f'KEY = "{HIDDEN}"  # do not share'


def test_hides_private_keys_without_moving_lines() -> None:
    head, tail = "-----BEGIN RSA " + "PRIVATE KEY-----", "-----END RSA " + "PRIVATE KEY-----"
    text = f"a = 1\n{head}\nMIIEpAIBAAKC\nAQEA7bq\n{tail}\nb = 2"
    assert hide(text) == f"a = 1\n{head}\n{HIDDEN}\n{HIDDEN}\n{tail}\nb = 2"


@pytest.mark.parametrize(
    "code",
    [
        "token = issue_token(user)",
        "PASSWORD = os.environ['PASSWORD']",
        "sk-button-primary { color: red }",
        "commit 4afe0007d1c2b3a4f5e6d7c8b9a0f1e2d3c4b5a6",
        "npm_config_registry=https://registry.npmjs.org",
    ],
)
def test_leaves_ordinary_code_alone(code: str) -> None:
    assert hide(code) == code


@given(st.text())
def test_never_changes_the_number_of_lines(text: str) -> None:
    assert hide(text).count("\n") == text.count("\n")


def test_an_answer_never_contains_a_key(project: Path) -> None:
    (project / "auth/storage.py").write_text(f'def open_storage():\n    return "{KEYS[0]}"\n')
    answer = Codelamp(project).find("open_storage")
    assert "def open_storage" in answer.render()
    assert KEYS[0] not in answer.render() + json.dumps(answer.to_dict())


def test_files_outside_the_project_are_never_shown(project: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.py").write_text("def private_marker():\n    pass\n")
    (project / "linked").symlink_to(outside, target_is_directory=True)
    (project / "auth/link.py").symlink_to(outside / "private.py")
    (project / ".env").write_text("private_marker=1\n")
    assert "def private_marker" not in Codelamp(project).find("private_marker").render()

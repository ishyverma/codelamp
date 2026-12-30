"""The page's server: right answers, escaped code, and no access from other websites."""

import re
import shutil
import socket
from html import unescape
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from codelamp import CodelampError, grep
from codelamp.web import create_app, serve

URL = "http://127.0.0.1"
QUESTION = "refreshToken is ignored after login"


def client(project: Path, base_url: str = URL) -> TestClient:
    return TestClient(create_app(project), base_url=base_url)


def ask(page: TestClient, task: str = QUESTION, max_tokens: int = 800) -> dict[str, Any]:
    response = page.post("/api/ask", json={"task": task, "max_tokens": max_tokens})
    assert response.status_code == 200
    return response.json()


def plain(lines: list[str]) -> str:
    return unescape(re.sub(r"<[^>]+>", "", "\n".join(lines)))


@pytest.mark.parametrize(
    "path",
    ["/", "/page.css", "/page.js", "/icon.svg", "/instrument-sans.woff2", "/jetbrains-mono.woff2"],
)
def test_serves_the_page(project: Path, path: str) -> None:
    response = client(project).get(path)
    assert response.status_code == 200
    assert "default-src 'none'" in response.headers["content-security-policy"]


@pytest.mark.parametrize("limit", [200, 400, 800, 8000])
def test_shows_the_real_code_within_the_limit(project: Path, limit: int) -> None:
    answer = ask(client(project), max_tokens=limit)["codelamp"]
    assert answer["tokens"] <= limit
    for pick in answer["picks"]:
        source = (project / pick["path"]).read_text().split("\n")
        assert plain(pick["lines"]) == "\n".join(source[pick["start"] - 1 : pick["end"]])
        assert pick["reasons"]


@pytest.mark.skipif(not shutil.which("rg"), reason="needs ripgrep")
def test_compares_with_grep(project: Path) -> None:
    grep = ask(client(project))["grep"]
    assert "refreshToken" in grep["keywords"]
    assert "auth/session.py" in {pick["path"] for pick in grep["picks"]}
    assert grep["tokens"] == sum(pick["tokens"] for pick in grep["picks"])


def test_works_without_ripgrep(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(grep.shutil, "which", lambda _: None)
    answer = ask(client(project))
    assert "ripgrep" in answer["grep"]["problem"]
    assert answer["codelamp"]["picks"]


def test_every_ranked_file_is_shown_named_or_left_out(project: Path) -> None:
    for number in range(30):
        text = f"def refreshToken_{number}(session):\n    return session\n"
        (project / f"auth/copy_{number}.py").write_text(text)
    answer = ask(client(project), max_tokens=300)["codelamp"]
    groups = {group["why"]: group["total"] for group in answer["left_out"]}
    assert groups["room"] > 0
    used = {item["path"] for item in answer["picks"] + answer["others"]}
    left = {item["path"] for group in answer["left_out"] for item in group["items"]}
    assert not used & left


def test_code_cannot_add_html_to_the_page(project: Path) -> None:
    for name in ("auth/evil.py", "auth/evil.js"):
        (project / name).write_text("def evil_marker():\n    x = '<img src=x onerror=alert(1)>'\n")
    answer = ask(client(project), "evil_marker", 4000)
    lines = [
        line
        for side in ("codelamp", "grep")
        for pick in answer[side].get("picks", [])
        for line in pick["lines"]
    ]
    assert any("&lt;img" in line for line in lines)
    assert not any("<img" in line for line in lines)


def test_sees_a_file_edited_between_questions(project: Path) -> None:
    page = client(project)
    ask(page)
    (project / "auth/logout.py").write_text("def purge_cookies(jar):\n    jar.clear()\n")
    picks = ask(page, "purge_cookies")["codelamp"]["picks"]
    assert picks[0]["path"] == "auth/logout.py"


def test_refuses_other_websites(project: Path) -> None:
    body = {"task": QUESTION, "max_tokens": 800}
    page = client(project)
    other = page.post("/api/ask", json=body, headers={"Origin": "http://evil.example"})
    assert other.status_code == 403
    assert client(project, "http://evil.example").get("/api/about").status_code == 400


@pytest.mark.parametrize(
    "body", [{}, {"task": "", "max_tokens": 800}, {"task": "x", "max_tokens": 1}]
)
def test_refuses_bad_questions(project: Path, body: dict[str, Any]) -> None:
    assert client(project).post("/api/ask", json=body).status_code == 400


def test_refuses_a_question_that_is_too_long(project: Path) -> None:
    body = {"task": "x" * 300_000, "max_tokens": 800}
    assert client(project).post("/api/ask", json=body).status_code == 413


def test_explains_a_busy_port(project: Path) -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        with pytest.raises(CodelampError, match="not available"):
            serve(project, taken.getsockname()[1], False, lambda _: None)

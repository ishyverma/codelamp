from pathlib import Path

import pytest

SESSION = '''"""Login sessions."""

import time


def create_session(user):
    return {"user": user, "expires": time.time() + 3600, "token": issue_token(user)}


def refreshToken(session):
    """Issue a new token when the old one has expired."""
    if session["expires"] < time.time():
        session["token"] = issue_token(session["user"])
        session["expires"] = time.time() + 3600
    return session


def issue_token(user):
    return f"{user}-{time.time()}"
'''
MIDDLEWARE = '''from auth.session import refreshToken


def login_required(handler):
    """Reject requests that have no valid login."""

    def wrapped(request):
        if request.session is None:
            raise PermissionError("login required")
        request.session = refreshToken(request.session)
        return handler(request)

    return wrapped
'''
CHART = '''def draw_bar_chart(values, width):
    """Draw a horizontal bar for every value."""
    longest = max(values)
    for value in values:
        print("#" * int(value / longest * width))
'''


@pytest.fixture(autouse=True)
def own_cache(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path_factory.mktemp("cache")
    monkeypatch.setenv("SEMBLE_CACHE_LOCATION", str(folder))
    return folder


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    for path, text in {
        "auth/session.py": SESSION,
        "auth/middleware.py": MIDDLEWARE,
        "charts/bars.py": CHART,
    }.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    return root

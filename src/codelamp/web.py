"""The web page: what was picked for a question, why, and what grep finds instead.

It listens on this machine only.
"""

import socket
import webbrowser
from collections import Counter as Tally
from collections.abc import Callable, Sequence
from functools import lru_cache
from importlib.resources import files
from itertools import groupby
from pathlib import Path
from threading import Lock
from typing import Any

import uvicorn
from pydantic import BaseModel, Field, ValidationError
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import TextLexer, get_lexer_for_filename
from pygments.util import ClassNotFound
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from codelamp.answer import MIN_BUDGET, PIECES_PER_FILE, Answer, Candidate, read_lines
from codelamp.bench import methods
from codelamp.engine import Codelamp
from codelamp.errors import CodelampError
from codelamp.grep import FileHits, grep
from codelamp.server import DEFAULT_CODE_SHARE
from codelamp.task import Task
from codelamp.tokens import count_tokens

_HOST = "127.0.0.1"
_MAX_TOKENS = 8000
_MAX_BODY = 200_000  # bytes, far more than any bug report
_LEFT_OUT_SHOWN = 12
_PAGE = {"/": ("index.html", "text/html"), "/page.css": ("page.css", "text/css")}
_PAGE["/icon.svg"] = ("icon.svg", "image/svg+xml")
_PAGE["/page.js"] = ("page.js", "text/javascript")
for _font in ("instrument-sans.woff2", "jetbrains-mono.woff2"):
    _PAGE[f"/{_font}"] = (f"fonts/{_font}", "font/woff2")
_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self';"
    " connect-src 'self'; font-src 'self'; img-src 'self' data:; base-uri 'none';"
    " form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}
_FORMATTER: HtmlFormatter[str] = HtmlFormatter(nowrap=True)

Json = dict[str, Any]


class Question(BaseModel):
    task: str = Field(min_length=1)
    max_tokens: int = Field(ge=MIN_BUDGET, le=_MAX_TOKENS)


class _Search:
    """Answers questions about one project. The last ranking is kept, so the slider is quick."""

    def __init__(self, project: Path) -> None:
        self._engine = Codelamp(project)
        self._lock = Lock()
        self._task = ""
        self._ranked: list[Candidate] = []
        self._hits: list[FileHits] = []
        self._no_grep = ""

    def about(self) -> Json:
        return {
            "project": self._engine.root.name,
            "files": self._engine.files,
        }

    def ask(self, question: Question) -> Json:
        with self._lock:
            if question.task != self._task:
                self._rank(question.task)
            answer = self._engine.fit(
                self._ranked, question.max_tokens, code_share=DEFAULT_CODE_SHARE
            )
            root = self._engine.root
            grep: Json = {"problem": self._no_grep}
            if not self._no_grep:
                grep = _grep(root, self._hits, question)
            return self.about() | {
                "codelamp": _codelamp(answer, self._ranked, root),
                "grep": grep,
            }

    def _rank(self, text: str) -> None:
        self._engine.refresh()
        self._ranked = self._engine.rank(text)
        self._no_grep = ""
        try:
            self._hits = grep(self._engine.root, Task.parse(text).keywords)
        except CodelampError:
            self._no_grep = "Install ripgrep to compare with grep."
        self._task = text


def _codelamp(answer: Answer, ranked: Sequence[Candidate], root: Path) -> Json:
    return {
        "tokens": answer.tokens,
        "text": answer.render(),
        "picks": [
            {
                "path": pick.path,
                "start": pick.start,
                "end": pick.end,
                "reasons": pick.reasons,
                "tokens": count_tokens(pick.render()),
                "lines": _colour(root, pick.path)[pick.start - 1 : pick.end],
            }
            for pick in answer.picks
        ],
        "others": [
            {"path": other.path, "start": other.start, "end": other.end}
            | {"names": [text for _, text in other.signatures]}
            for other in answer.others
        ],
        "left_out": left_out(answer, ranked),
    }


def left_out(answer: Answer, ranked: Sequence[Candidate]) -> list[Json]:
    """Ranked pieces that are not in the answer, grouped by what kept them out."""
    pieces = Tally(pick.path for pick in answer.picks)
    listed = {other.path for other in answer.others}
    groups: dict[str, list[Candidate]] = {"room": [], "file": []}
    for item in ranked:
        shown = any(
            pick.path == item.path and pick.start <= item.end and item.start <= pick.end
            for pick in answer.picks
        )
        if shown or item.path in listed:
            continue
        groups["file" if pieces[item.path] >= PIECES_PER_FILE else "room"].append(item)
    return [
        {
            "why": why,
            "total": len(items),
            "items": [
                {"path": i.path, "start": i.start, "end": i.end, "reasons": i.reasons}
                for i in items[:_LEFT_OUT_SHOWN]
            ],
        }
        for why, items in groups.items()
        if items
    ]


def _grep(root: Path, hits: list[FileHits], question: Question) -> Json:
    found = methods.grep_nearby(root, hits, question.max_tokens, count_tokens)
    picks: list[Json] = []
    for path, numbers in found.lines.items():
        if not numbers:
            continue
        colours = _colour(root, path)
        # Consecutive numbers share the same distance to their position.
        for _, run in groupby(enumerate(sorted(numbers)), lambda pair: pair[1] - pair[0]):
            lines = [number for _, number in run]
            code = "\n".join(read_lines(root, path)[lines[0] - 1 : lines[-1]])
            picks.append(
                {
                    "path": path,
                    "start": lines[0],
                    "end": lines[-1],
                    "tokens": count_tokens(f"{path}:{lines[0]}-{lines[-1]}\n{code}\n"),
                    "lines": colours[lines[0] - 1 : lines[-1]],
                }
            )
    return {
        "tokens": sum(pick["tokens"] for pick in picks),
        "picks": picks,
        "keywords": Task.parse(question.task).keywords,
        "matching_files": len(hits),
    }


def _colour(root: Path, path: str) -> list[str]:
    """Every line of a file as safe HTML."""
    try:
        return _colour_version(root, path, (root / path).stat().st_mtime_ns)
    except OSError:  # deleted since it was indexed
        return []


@lru_cache(maxsize=64)
def _colour_version(root: Path, path: str, _: int) -> list[str]:
    # Colouring the whole file, not just the piece, keeps strings that start earlier right.
    text = "\n".join(read_lines(root, path))
    try:
        lexer = get_lexer_for_filename(path, stripnl=False, ensurenl=False)
    except ClassNotFound:
        lexer = TextLexer(stripnl=False, ensurenl=False)
    return highlight(text, lexer, _FORMATTER).split("\n")


def create_app(project: Path) -> Starlette:
    """The page and its one question endpoint, for one project."""
    search = _Search(project)

    async def page(request: Request) -> Response:
        name, kind = _PAGE[request.url.path]
        body = (files("codelamp") / "page" / name).read_bytes()
        return Response(body, media_type=kind, headers=_HEADERS)

    async def about(_: Request) -> Response:
        return JSONResponse(search.about(), headers=_HEADERS)

    async def ask(request: Request) -> Response:
        def refuse(message: str, status: int) -> Response:
            return JSONResponse({"error": message}, status, headers=_HEADERS)

        origin = request.headers.get("origin")
        if origin and origin != f"http://{request.headers['host']}":
            return refuse("Requests from other sites are not allowed.", 403)
        if int(request.headers.get("content-length") or _MAX_BODY + 1) > _MAX_BODY:
            return refuse("That text is too long.", 413)
        try:
            question = Question.model_validate_json(await request.body())
        except ValidationError:
            return refuse("The question or the limit is not valid.", 400)
        try:
            return JSONResponse(await run_in_threadpool(search.ask, question), headers=_HEADERS)
        except CodelampError as error:
            return refuse(str(error), 422)

    return Starlette(
        routes=[
            *(Route(path, page) for path in _PAGE),
            Route("/api/about", about),
            Route("/api/ask", ask, methods=["POST"]),
        ],
        # Stops another website from reaching the page through a name that points here.
        middleware=[Middleware(TrustedHostMiddleware, allowed_hosts=[_HOST, "localhost"])],
    )


def serve(project: Path, port: int, open_browser: bool, ready: Callable[[str], None]) -> None:
    """Run the page until interrupted."""
    app = create_app(project)
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind((_HOST, port))
        except OSError as error:
            raise CodelampError(f"Port {port} is not available") from error
        listener.listen()  # so a browser that opens early waits instead of failing
        url = f"http://{_HOST}:{listener.getsockname()[1]}"
        ready(url)
        if open_browser:
            webbrowser.open(url)
        uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=[listener])

"""Connects codelamp to Claude Code, checks that it really works, and undoes it."""

import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import TextContent
from semble.cache import find_index_from_cache_folder

from codelamp.engine import Codelamp
from codelamp.errors import CodelampError
from codelamp.tokens import count_tokens

NAME = "codelamp"
_CALL_TIMEOUT = 120  # seconds, enough to build a large index
_CALL_LIMIT = 400  # tokens


def server_command(root: Path) -> list[str]:
    """What an agent runs. Full paths, because agents start it from anywhere."""
    return [sys.executable, "-m", "codelamp", "mcp", str(root)]


def check(project: Path) -> Iterator[tuple[bool | None, str]]:
    """Try each part for real. False needs fixing, None is only good to know."""
    try:
        engine = Codelamp(project, fallback=False)
        yield True, f"Search works. {engine.files:,} files indexed in {engine.root}"
    except Exception as error:
        yield False, f"Search does not work. {error}"
        if not project.expanduser().is_dir():
            return
    if shutil.which("rg"):
        yield True, "ripgrep is installed, for the backup search and the grep comparison"
    else:
        yield None, "ripgrep is not installed. codelamp works, but has no backup if search fails"
    try:
        tokens = anyio.run(_call, project.expanduser().resolve())
        yield True, f"The MCP server answered a real question with {tokens} tokens"
    except Exception as error:
        yield False, f"The MCP server did not answer. {_innermost(error)}"


async def _call(root: Path) -> int:
    command, *arguments = server_command(root)
    server = StdioServerParameters(command=command, args=arguments, env=dict(os.environ))
    with anyio.fail_after(_CALL_TIMEOUT), open(os.devnull, "w") as quiet:  # noqa: PTH123
        async with stdio_client(server, errlog=quiet) as streams, ClientSession(*streams) as agent:
            await agent.initialize()
            question = {"task": "where does the program start", "max_tokens": _CALL_LIMIT}
            result = await agent.call_tool("find_code", question)
    part = result.content[0]
    text = part.text if isinstance(part, TextContent) else ""
    if result.is_error:
        raise CodelampError(text)
    if not 0 < count_tokens(text) <= _CALL_LIMIT:
        raise CodelampError("It ignored the token limit")
    return count_tokens(text)


def _innermost(error: BaseException) -> BaseException:
    while isinstance(error, BaseExceptionGroup):
        error = error.exceptions[0]
    return error


def connect(project: Path) -> None:
    """Add codelamp to Claude Code, for this project only."""
    root = project.expanduser().resolve()
    _claude("remove", NAME, root=root)  # an older entry may point to a moved install
    done = _claude("add", NAME, "--", *server_command(root), root=root)
    if done.returncode:
        raise CodelampError(f"Claude Code refused: {(done.stderr or done.stdout).strip()}")


def disconnect(project: Path) -> list[str]:
    """Undo connect and delete this project's index. Returns what was removed."""
    root = project.expanduser().resolve()
    removed: list[str] = []
    if shutil.which("claude") and _claude("remove", NAME, root=root).returncode == 0:
        removed.append("the connection to Claude Code")
    index = find_index_from_cache_folder(str(root))
    if index.exists():
        shutil.rmtree(index)
        removed.append("the index")
    return removed


def _claude(action: str, *arguments: str, root: Path) -> subprocess.CompletedProcess[str]:
    claude = shutil.which("claude")
    if not claude:
        raise CodelampError("Claude Code is not installed, so there is nothing to connect to")
    command = [claude, "mcp", action, "--scope", "local", *arguments]
    return subprocess.run(command, cwd=root, capture_output=True, text=True, check=False)

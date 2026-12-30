"""Talks to the real server the way an agent does."""

import sys
from pathlib import Path

import anyio
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import TextContent

from codelamp import CodelampError
from codelamp.server import create_server
from codelamp.tokens import count_tokens


def test_agent_finds_code_and_sees_later_edits(project: Path, own_cache: Path) -> None:
    async def talk() -> None:
        server = StdioServerParameters(
            command=sys.executable,
            args=["-m", "codelamp", "mcp", str(project)],
            env={"SEMBLE_CACHE_LOCATION": str(own_cache)},
        )
        async with stdio_client(server) as streams, ClientSession(*streams) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            assert [tool.name for tool in tools] == ["find_code"]

            async def ask(**arguments: object) -> tuple[bool, str]:
                result = await session.call_tool("find_code", dict(arguments))
                part = result.content[0]
                assert isinstance(part, TextContent)
                return bool(result.is_error), part.text

            failed, text = await ask(task="refreshToken is ignored after login", max_tokens=400)
            assert not failed
            assert "auth/session.py" in text
            assert count_tokens(text) <= 400

            (project / "auth/logout.py").write_text("def purge_cookies(jar):\n    jar.clear()\n")
            _, text = await ask(task="purge_cookies")
            assert "auth/logout.py" in text

            failed, text = await ask(task="   ")
            assert failed
            assert "empty" in text

    anyio.run(talk)


def test_refuses_a_missing_folder(tmp_path: Path) -> None:
    with pytest.raises(CodelampError, match="Not a folder"):
        create_server(tmp_path / "gone")

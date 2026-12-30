"""The MCP server: one tool, so the agent has nothing to choose between."""

from pathlib import Path
from threading import Lock
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from finder.answer import MIN_BUDGET
from finder.engine import Finder, FinderError

# Chosen on the tuning tasks with Claude Code. Longer answers saved a few more steps, but the agent
# then stopped looking too early and missed files.
DEFAULT_LIMIT = 800
DEFAULT_CODE_SHARE = 0.3
_MAX_LIMIT = 20_000


def create_server(
    project: Path, limit: int = DEFAULT_LIMIT, code_share: float = DEFAULT_CODE_SHARE
) -> MCPServer:
    """A server for one project. The index loads on the first call, so connecting is instant."""
    if not project.expanduser().is_dir():
        raise FinderError(f"Not a folder: {project}")
    server = MCPServer("finder")
    lock = Lock()
    engine: Finder | None = None

    @server.tool()
    def find_code(  # pyright: ignore[reportUnusedFunction]
        task: Annotated[str, Field(description="The bug report, request or question, in full.")],
        max_tokens: Annotated[
            int, Field(description="Upper limit for the answer.", ge=MIN_BUDGET, le=_MAX_LIMIT)
        ] = limit,
    ) -> str:
        """Find where in this project a task needs work.

        Returns the best matching code, then other likely places as path:lines, best first.
        Open those lines directly instead of searching for the same thing again.
        """
        nonlocal engine
        with lock:
            try:
                if engine is None:
                    engine = Finder(project)
                else:
                    engine.refresh()
                return engine.find(task, max_tokens, code_share=code_share).render()
            except FinderError as error:
                raise ToolError(str(error)) from error

    return server

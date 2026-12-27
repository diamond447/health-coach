"""Group 7: push notifications."""

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from health_coach.mcp_server.common import WRITE_EXTERNAL, add_tool
from health_coach.notify.ntfy import NotifyError
from health_coach.notify.ntfy import send_notification as _send_notification


def send_notification(
    title: str,
    body: str,
    priority: Annotated[int, Field(ge=1, le=5, description="5 is urgent")] = 3,
    tags: Annotated[list[str] | None, Field(description="ntfy tags")] = None,
) -> dict[str, Any]:
    """Send a push notification to the user's phone."""
    try:
        return _send_notification(title=title, body=body, priority=priority, tags=tags)
    except NotifyError as exc:
        raise ToolError(str(exc)) from exc


def register(server: MCPServer) -> None:
    add_tool(server, send_notification, WRITE_EXTERNAL)

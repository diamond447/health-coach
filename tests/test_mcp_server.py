import json

from starlette.testclient import TestClient

from health_coach.mcp_server.server import create_server, lean_schema


def test_healthz() -> None:
    app = create_server().streamable_http_app()
    with TestClient(app) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


async def test_tool_list_is_lean() -> None:
    from mcp import Client

    async with Client(create_server()) as client:
        tools = (await client.list_tools()).tools
    # What every conversation pays before the first question: 37,000 characters until
    # December 2026.
    size = sum(len(t.name + (t.description or "") + json.dumps(t.input_schema)) for t in tools)
    assert size < 21_000
    for tool in tools:
        assert tool.output_schema is None, tool.name
        schema = json.dumps(tool.input_schema)
        # Only a property that is really called "title" may remain.
        assert '"title": "' not in schema, tool.name
    log_session = next(t for t in tools if t.name == "log_exercise_session")
    assert "activity_type" in log_session.input_schema["properties"]


def test_lean_schema() -> None:
    schema = {
        "title": "Args",
        "type": "object",
        "properties": {
            "title": {"title": "Title", "type": "string"},
            "day": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "default": None,
                "description": "Local day",
                "title": "Day",
            },
        },
    }
    assert lean_schema(schema) == {
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "day": {"type": "string", "description": "Local day"},
        },
    }

"""End-to-end Streamable HTTP discovery, authentication, read and error handling."""

import socket
import threading
import time

from mcp.server.fastmcp import FastMCP
from starlette.responses import Response
import uvicorn


def test_loopback_streamable_http(client, monkeypatch):
    observed = []
    server = FastMCP("Synthetic meeting", stateless_http=True, json_response=True)

    @server.tool()
    def get_transcript(meeting_id: str) -> dict[str, str]:
        if meeting_id != "sample":
            raise ValueError("unknown meeting")
        observed.append(meeting_id)
        return {"transcript": "面试官：如何测量延迟？\n候选人：我使用端到端计时。"}

    mcp = server.streamable_http_app()

    async def authenticated(scope, receive, send):
        if (
            scope["type"] == "http"
            and (b"authorization", b"Bearer test-only") not in scope["headers"]
        ):
            return await Response(status_code=401)(scope, receive, send)
        await mcp(scope, receive, send)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        app = uvicorn.Server(
            uvicorn.Config(authenticated, log_level="error", ws="none", lifespan="on")
        )
        thread = threading.Thread(
            target=app.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            for _ in range(100):
                if app.started:
                    break
                time.sleep(0.03)
            assert app.started
            monkeypatch.setenv("OFFERNOTE_MCP_URL", f"http://127.0.0.1:{port}/mcp")
            monkeypatch.setenv("OFFERNOTE_MCP_TOOL", "get_transcript")
            monkeypatch.setenv("OFFERNOTE_MCP_FIELD", "meeting_id")
            monkeypatch.setenv("OFFERNOTE_MCP_TOKEN", "test-only")
            path = "/api/transcripts/preview"

            def fetch():
                return client.post(path, json={"meeting_id": "sample"})

            assert fetch().json()["text"].startswith("面试官")
            monkeypatch.setenv("OFFERNOTE_MCP_TOOL", "other")
            assert fetch().status_code == 502
            monkeypatch.setenv("OFFERNOTE_MCP_TOKEN", "bad-token")
            result = fetch()
            assert result.status_code == 502 and "bad-token" not in result.text
            assert observed == ["sample"]
        finally:
            app.should_exit = True
            thread.join(5)
            assert not thread.is_alive()

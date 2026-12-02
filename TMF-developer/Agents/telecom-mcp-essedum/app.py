"""Essedum entry point for the telecom MCP tool server.

The FastMCP tools (mcp_server/server.py) are hosted inside a FastAPI app so the
service fits Essedum's MCP type (serverFramework=fastapi). Two transports are
served on port 8800:
  - streamable HTTP  -> /mcp      (protocol: http-stream)
  - SSE              -> /sse      (protocol: sse)
"""
import contextlib
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uvicorn  # noqa: E402
from fastapi import FastAPI  # noqa: E402

from mcp_server.server import mcp  # noqa: E402

# Build both transport apps once and copy their routes into the FastAPI app.
_streamable_app = mcp.streamable_http_app()
_sse_app = mcp.sse_app()


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI):
    # The streamable-HTTP transport needs its session manager running.
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Telecom MCP Tool Server", lifespan=lifespan)
app.router.routes.extend(_streamable_app.routes)
app.router.routes.extend(_sse_app.routes)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "server": mcp.name}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8800")))

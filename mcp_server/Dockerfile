# Telecom tool server (FastMCP, streamable-HTTP on :8800/mcp).
# Build context: essedum-platform/ root, because server.py imports the
# shared/ package that lives in new-triaging-agent/.
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MCP_HOST=0.0.0.0 \
    MCP_PORT=8800 \
    MCP_TRANSPORT=streamable-http

WORKDIR /app

COPY new-triaging-agent/requirements.txt ./requirements.txt
RUN pip install -r requirements.txt

COPY new-triaging-agent/shared/ ./shared/
COPY mcp_server/ ./mcp_server/

EXPOSE 8800
CMD ["python", "-m", "mcp_server.server"]

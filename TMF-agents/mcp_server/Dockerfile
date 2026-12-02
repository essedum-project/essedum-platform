# TMF MCP tool server (FastMCP, streamable-HTTP on 8800).
# Build context: TMF-agents/   (docker build -f mcp_server/Dockerfile .)
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app \
    MCP_TRANSPORT=streamable-http \
    FASTMCP_HOST=0.0.0.0 \
    FASTMCP_PORT=8800

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY shared/ ./shared/
COPY mcp_server/ ./mcp_server/

RUN useradd -r -u 10001 app && chown -R app /app
USER app

EXPOSE 8800
HEALTHCHECK --interval=20s --timeout=5s --start-period=15s --retries=5 \
  CMD python -c "import socket;socket.create_connection(('127.0.0.1',8800),3)" || exit 1

CMD ["python", "-m", "mcp_server.server"]

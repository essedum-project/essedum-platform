# Network Triaging Agent (A2A-T, FastAPI, port 8086).
# Build context: TMF-agents/   (docker build -f new-triaging-agent/Dockerfile .)
# a2a_telecom is copied from A2A-T/src/python, so no manual vendor/ step.
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    A2AT_PYTHON_PATH=/app/vendor \
    PYTHONPATH=/app:/app/vendor \
    AGENT_PORT=8086

WORKDIR /app

COPY new-triaging-agent/requirements.txt .
RUN pip install -r requirements.txt

COPY A2A-T/src/python/a2a_telecom/ ./vendor/a2a_telecom/
COPY A2A-T/src/python/a2a_fabric/  ./vendor/a2a_fabric/
COPY new-triaging-agent/shared/ ./shared/
COPY new-triaging-agent/triaging_agent/ ./triaging_agent/

RUN useradd -r -u 10001 app && chown -R app /app
USER app

EXPOSE 8086
HEALTHCHECK --interval=20s --timeout=5s --start-period=20s --retries=5 \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8086/healthz',timeout=3)" || exit 1

CMD ["python", "-m", "triaging_agent.agent"]

# Network Triaging Agent (A2A-T, FastAPI, port 8086).
# Build context: the new-triaging-agent/ folder itself (this is what the
# deployment pipeline zips and builds). All COPY paths are relative to it.
# a2a_telecom and a2a_fabric are vendored under vendor/ (copied from
# A2A-T/src/python) so the image builds without the rest of the repo.
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    A2AT_PYTHON_PATH=/app/vendor \
    PYTHONPATH=/app:/app/vendor \
    AGENT_PORT=8086

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY vendor/ ./vendor/
COPY shared/ ./shared/
COPY triaging_agent/ ./triaging_agent/

RUN useradd -r -u 10001 app && chown -R app /app
USER app

EXPOSE 8086
HEALTHCHECK --interval=20s --timeout=5s --start-period=20s --retries=5 \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8086/healthz',timeout=3)" || exit 1

CMD ["python", "-m", "triaging_agent.agent"]

# Network Triaging Agent (A2A-T, FastAPI).
# Build context: new-triaging-agent/
# Requires the a2a_telecom package vendored at vendor/a2a_telecom/ before building.
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    A2AT_PYTHON_PATH=/app/vendor \
    PYTHONPATH=/app

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY vendor/ ./vendor/
COPY shared/ ./shared/
COPY triaging_agent/ ./triaging_agent/

EXPOSE 8080
CMD ["uvicorn", "triaging_agent.agent:app", "--host", "0.0.0.0", "--port", "8080"]

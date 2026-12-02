# DEV-ONLY stand-in for the GCP Adapter/Fabric. Build context: dev-adapter-stub/
FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
RUN pip install "fastapi>=0.110" "uvicorn[standard]>=0.27"
COPY app.py .
RUN useradd -r -u 10001 app && chown -R app /app
USER app
EXPOSE 8090
HEALTHCHECK --interval=15s --timeout=5s --retries=5 \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8090/healthz',timeout=3)" || exit 1
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8090"]

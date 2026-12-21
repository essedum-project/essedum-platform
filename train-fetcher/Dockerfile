# Init container (fetch-inputs) for MTaaS training runs. Copies ESSEDUM_INPUT_URI into /workspace/inputs.
# Built by aks-deployment/build-and-push.sh (target: train-fetcher) as ${DOCKER_REGISTRY}/train-fetcher:${IMAGE_TAG}.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /opt/train-fetcher
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY fetch_inputs.py .
RUN chmod 0644 fetch_inputs.py && useradd -r -u 10001 fetcher
USER 10001

ENTRYPOINT ["python", "/opt/train-fetcher/fetch_inputs.py"]

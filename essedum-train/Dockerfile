# Trainer image for MTaaS runs. The executor starts it with:  python -m essedum_train.run <module>:<function>
# BASE_IMAGE is overridable, e.g. a CUDA/PyTorch image for GPU training:
#   docker build --build-arg BASE_IMAGE=pytorch/pytorch:2.4.0-cuda12.1-cudnn9-runtime -t essedum/train-hf:1.0 .
ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /opt/essedum-train
COPY requirements.txt .
# boto3 is needed by the S3 storage backend (imported lazily). Add your ML libraries (torch, transformers, ...) below
# or in a child image.
RUN pip install -r requirements.txt boto3

COPY essedum_train/ ./essedum_train/
RUN chmod -R a+rX /opt/essedum-train
ENV PYTHONPATH=/opt/essedum-train

# Training code goes in /workspace (the executor mounts the workspace volume there).
WORKDIR /workspace
RUN useradd -r -u 10001 trainer && chown trainer /workspace
USER 10001

ENTRYPOINT ["python", "-m", "essedum_train.run"]

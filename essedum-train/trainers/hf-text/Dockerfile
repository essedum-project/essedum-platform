# MTaaS Hugging Face text-classification trainer (CPU build; runs on GPU nodes too if given a CUDA torch, see below).
# Adds PyTorch + Transformers and train.py on top of the essedum-train SDK image. The executor starts it with
#   python -m essedum_train.run train:main
#
# Build in the registry (no local Docker needed):
#   az acr build -r acrreq0762935 -t essedum-train-hf:v1 essedum-train/trainers/hf-text/
#
# GPU variant: build FROM a CUDA base instead:
#   az acr build -r acrreq0762935 -t essedum-train-hf-cuda:v1 --build-arg TORCH_INDEX=https://download.pytorch.org/whl/cu121 ...
ARG BASE=acrreq0762935.azurecr.io/essedum-train:V21
FROM ${BASE}

USER root
ARG TORCH_INDEX=https://download.pytorch.org/whl/cpu
ENV PIP_NO_CACHE_DIR=1 \
    HF_HUB_DISABLE_TELEMETRY=1 \
    TOKENIZERS_PARALLELISM=false \
    TRANSFORMERS_NO_ADVISORY_WARNINGS=1 \
    HF_HOME=/workspace/.hf-home

# Behind a TLS-inspecting proxy (e.g. Zscaler) pass the CA bundle as a build secret. It is only mounted for these two
# steps and is not kept in the image:
#   docker build --secret id=cabundle,src=/etc/ssl/certs/ca-certificates.crt -t ... hf-text/
RUN --mount=type=secret,id=cabundle,required=false \
    if [ -f /run/secrets/cabundle ]; then export PIP_CERT=/run/secrets/cabundle; fi; \
    pip install torch --index-url ${TORCH_INDEX} \
 && pip install "transformers>=4.44" safetensors numpy

# Bake the default base model so a run needs no outbound access to huggingface.co.
RUN --mount=type=secret,id=cabundle,required=false \
    if [ -f /run/secrets/cabundle ]; then export REQUESTS_CA_BUNDLE=/run/secrets/cabundle SSL_CERT_FILE=/run/secrets/cabundle; fi; \
    python -c "from transformers import AutoTokenizer, AutoModelForSequenceClassification as M; \
n='distilbert-base-uncased'; AutoTokenizer.from_pretrained(n, cache_dir='/opt/hf-cache'); \
M.from_pretrained(n, cache_dir='/opt/hf-cache', num_labels=2)"

# --chmod: the pod runs as uid 10001, so the file must be world-readable whatever umask built the image.
COPY --chmod=0644 train.py /opt/essedum-train/train.py
RUN chmod -R a+rX /opt/hf-cache /opt/essedum-train

USER 10001

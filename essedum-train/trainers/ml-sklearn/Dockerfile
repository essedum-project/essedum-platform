# MTaaS runtime image for saved pipelines that use classic ML libraries (pandas, numpy, scikit-learn, xgboost).
# CPU only. A saved pipeline runs in this image as
#   python -m essedum_train.pipeline SCRIPT|SDK <file>
# so the template that points at it needs no trainer module of its own.
#
# Why it exists: a training pod runs as uid 10001 with no home directory and cannot `pip install` at start-up, and
# the generated pipeline scripts begin with exactly such a block. With the packages already in the image that block
# only prints "Requirement already satisfied", needs no network and writes nothing.
#
# BASE must be an essedum-train image built from this repository after essedum_train/pipeline.py was added. The
# self-check below fails the build otherwise, so a stale base can never reach the registry.
#
# Build (see trainers/README.md, "Rebuild"). Behind a TLS-inspecting proxy such as Zscaler pass the CA bundle as a
# build secret; it is only mounted for the install step and is not kept in the image:
#   docker build --build-arg BASE=acrreq0762935.azurecr.io/essedum-train:V23 \
#     --secret id=cabundle,src=/etc/ssl/certs/ca-certificates.crt \
#     -t acrreq0762935.azurecr.io/essedum-train-ml:v1 trainers/ml-sklearn/
ARG BASE=acrreq0762935.azurecr.io/essedum-train:V23
FROM ${BASE}

USER root
ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY requirements.txt /tmp/ml-requirements.txt
RUN --mount=type=secret,id=cabundle,required=false \
    if [ -f /run/secrets/cabundle ]; then export PIP_CERT=/run/secrets/cabundle; fi; \
    pip install -r /tmp/ml-requirements.txt \
 && rm -f /tmp/ml-requirements.txt

# Fails the build when the base lacks the pipeline runner or a library did not install.
RUN python -c "import essedum_train.pipeline, pandas, numpy, scipy, sklearn, xgboost, joblib; print('ml runtime ok')"

USER 10001

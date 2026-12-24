ARG BASE=acrreq0762935.azurecr.io/essedum-train:V21
FROM ${BASE}
# --chmod: the pod runs as uid 10001, so the file must be world-readable whatever umask built the image.
COPY --chmod=0644 smoke_train.py /opt/essedum-train/smoke_train.py

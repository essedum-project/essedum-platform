"""Settings: conf/conf.ini with environment-variable overrides (ENV wins)."""
import configparser
import os

_cp = configparser.ConfigParser()
_cp.read(os.environ.get("EXECUTOR_CONF", os.path.join(os.path.dirname(__file__), "conf", "conf.ini")))


def _get(section, key, default="", env=None):
    if env and os.environ.get(env) not in (None, ""):
        return os.environ[env]
    if section == "DEFAULT":
        return _cp["DEFAULT"].get(key, default)
    return _cp.get(section, key, fallback=default) if _cp.has_section(section) else default


EXECUTER_NAME = _get("DEFAULT", "executer_name", "k8s-training-executer", "EXECUTER_NAME")
PORT = int(_get("DEFAULT", "port", "5010", "PYJOB_EXECUTER_PORT"))  # design: py-job-k8s-training-executer on 5010
API_TOKEN = _get("DEFAULT", "api_token", "", "EXECUTOR_API_TOKEN")
# Temporary: run without caller authentication (same as the CPU py-job-executer). Explicit opt-in only;
# when false (default) the executor fails closed without a configured token.
AUTH_DISABLED = _get("DEFAULT", "auth_disabled", "false", "EXECUTOR_AUTH_DISABLED").strip().lower() in ("1", "true", "yes")

NAMESPACE = _get("KUBERNETES", "namespace", "essedum-training", "TRAINING_NAMESPACE")
FETCHER_IMAGE = _get("KUBERNETES", "fetcher_image", "essedum/train-fetcher:1.0", "TRAIN_FETCHER_IMAGE")
DEFAULT_IMAGE = _get("KUBERNETES", "default_trainer_image", "essedum/train-hf:1.0")
DEFAULT_ENTRYPOINT = [s.strip() for s in _get("KUBERNETES", "default_entrypoint", "python,-m,essedum_train.run").split(",") if s.strip()]
ACTIVE_DEADLINE = int(_get("KUBERNETES", "active_deadline_seconds", "86400"))
TTL_AFTER_FINISHED = int(_get("KUBERNETES", "ttl_seconds_after_finished", "3600"))
WORKSPACE_SIZE = _get("KUBERNETES", "workspace_size", "200Gi")
SHM_SIZE = _get("KUBERNETES", "shm_size", "16Gi")
GPU_POOL_LABEL = _get("KUBERNETES", "gpu_pool_label", "essedum/gpu-pool")
GPU_TYPE_LABEL = _get("KUBERNETES", "gpu_type_label", "nvidia.com/gpu.product")
PRIORITY_PREFIX = _get("KUBERNETES", "priority_class_prefix", "essedum-training-")
IMAGE_PULL_SECRET = _get("KUBERNETES", "image_pull_secret", "")
CAPACITY_CACHE_SECONDS = int(_get("KUBERNETES", "capacity_cache_seconds", "15"))
# /cluster/info: node pool label (AKS sets kubernetes.azure.com/agentpool) and display name of the cluster.
NODE_POOL_LABELS = [s.strip() for s in _get("KUBERNETES", "node_pool_labels",
                    "kubernetes.azure.com/agentpool,agentpool,eks.amazonaws.com/nodegroup,cloud.google.com/gke-nodepool",
                    "NODE_POOL_LABELS").split(",") if s.strip()]
CLUSTER_NAME = _get("KUBERNETES", "cluster_name", "", "CLUSTER_NAME")
# /cluster/info "usage" block. Live CPU/memory come from metrics.k8s.io (needs metrics-server; AKS ships it).
# GPU VRAM total = per-GPU memory in MiB (label set by NVIDIA GPU feature discovery) x GPUs on the node.
# GPU VRAM used is read from a Prometheus that scrapes the DCGM exporter; leave the URL empty to report it as unknown.
GPU_MEMORY_LABEL = _get("KUBERNETES", "gpu_memory_label", "nvidia.com/gpu.memory", "GPU_MEMORY_LABEL")
PROMETHEUS_URL = _get("KUBERNETES", "prometheus_url", "", "PROMETHEUS_URL").rstrip("/")
VRAM_USED_QUERY = _get("KUBERNETES", "vram_used_query", "sum(DCGM_FI_DEV_FB_USED)", "VRAM_USED_QUERY")  # MiB

STORAGE_ENDPOINT = _get("STORAGE", "endpoint_url", "", "STORAGE_ENDPOINT_URL")
STORAGE_BUCKET = _get("STORAGE", "bucket", "essedum-training", "STORAGE_BUCKET")
STORAGE_REGION = _get("STORAGE", "region", "us-east-1", "STORAGE_REGION")
STORAGE_ACCESS_KEY = os.environ.get("STORAGE_ACCESS_KEY", "")
STORAGE_SECRET_KEY = os.environ.get("STORAGE_SECRET_KEY", "")

# The executor does not call ICIP. ICIP reads state through GET /training/runs/{id}/status (RunStatusPoller)
# and reconciles stale runs (ReconcilerJob), and the pod SDK posts events with the per-run callback token.

# Labels / exit codes (training contract v1)
L_RUN, L_PROJECT, L_ATTEMPT = "essedum/run", "essedum/project", "essedum/attempt"
EXIT_PERMANENT, EXIT_GATE_FAILED, EXIT_STORAGE_FULL = 42, 43, 44
TRAINER, FETCHER = "trainer", "fetch-inputs"

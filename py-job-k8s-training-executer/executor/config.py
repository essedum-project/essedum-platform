"""Runtime configuration, read from environment variables."""
import os
from dataclasses import dataclass


def _bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Config:
    namespace: str = "essedum-training"
    gpu_pool_label: str = "essedum/gpu-pool"
    storage_endpoint: str = "http://minio:9000"
    storage_bucket: str = "essedum-training"
    # Storage credentials copied into each run's Secret. Never logged, never in run state.
    storage_access_key: str = ""
    storage_secret_key: str = ""
    max_job_seconds: int = 86400
    ttl_after_finished: int = 3600
    fetcher_image: str = "essedum/train-fetcher:1.0"
    default_pool: str = "a100"
    priority_class_prefix: str = "essedum-training-"
    cpu_only: bool = False
    reconcile_interval: int = 60
    icip_base_url: str = "http://icip-service:8082"
    # Auth: ICIP's Keycloak client-credentials token (JWT).
    auth_enabled: bool = True
    jwks_url: str = ""
    jwt_audience: str = "essedum-training-executor"
    jwt_issuer: str = ""
    # Static token fallback for dev / kind clusters (never for prod).
    static_token: str = ""
    kubeconfig: str = ""  # empty -> in-cluster, then default kubeconfig

    @classmethod
    def from_env(cls) -> "Config":
        e = os.environ
        return cls(
            namespace=e.get("TRAINING_NAMESPACE", cls.namespace),
            gpu_pool_label=e.get("GPU_POOL_LABEL", cls.gpu_pool_label),
            storage_endpoint=e.get("STORAGE_ENDPOINT", cls.storage_endpoint),
            storage_bucket=e.get("STORAGE_BUCKET", cls.storage_bucket),
            storage_access_key=e.get("STORAGE_ACCESS_KEY", ""),
            storage_secret_key=e.get("STORAGE_SECRET_KEY", ""),
            max_job_seconds=int(e.get("MAX_JOB_SECONDS", cls.max_job_seconds)),
            ttl_after_finished=int(e.get("JOB_TTL_SECONDS", cls.ttl_after_finished)),
            fetcher_image=e.get("FETCHER_IMAGE", cls.fetcher_image),
            default_pool=e.get("DEFAULT_GPU_POOL", cls.default_pool),
            cpu_only=_bool("CPU_ONLY"),
            reconcile_interval=int(e.get("RECONCILE_INTERVAL", cls.reconcile_interval)),
            icip_base_url=e.get("ICIP_BASE_URL", cls.icip_base_url),
            auth_enabled=_bool("AUTH_ENABLED", True),
            jwks_url=e.get("JWKS_URL", ""),
            jwt_audience=e.get("JWT_AUDIENCE", cls.jwt_audience),
            jwt_issuer=e.get("JWT_ISSUER", ""),
            static_token=e.get("STATIC_SERVICE_TOKEN", ""),
            kubeconfig=e.get("KUBECONFIG_PATH", ""),
        )

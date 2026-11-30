"""Run context: everything the executor and ICIP pass in ESSEDUM_* environment variables."""
import json
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional

from .errors import PermanentError


@dataclass(frozen=True)
class RunContext:
    run_id: str
    attempt: int
    project_id: str
    bucket: str                              # "s3://essedum-training" (or memory:// in tests)
    storage_endpoint: Optional[str] = None   # MinIO/S3 endpoint URL
    resume_from: Optional[str] = None        # checkpoint URI to restore from
    callback_url: Optional[str] = None       # ICIP /internal/runs/{id}/events
    callback_token: Optional[str] = None     # per-run bearer token
    input_uri: Optional[str] = None          # dataset location for the run
    input_local: Optional[str] = None        # where the init container put the inputs
    params: Dict[str, Any] = field(default_factory=dict)
    eval_gates: List[Dict[str, Any]] = field(default_factory=list)
    workflow_ref: Optional[str] = None       # "module:attribute" of the Workflow
    image_digest: str = "unknown"
    code_commit: str = "unknown"
    workspace: str = "/workspace"
    spool_dir: str = "/workspace/.essedum"

    @property
    def run_root(self) -> str:
        """Object-storage prefix for this run: {project}/{run_uuid}/."""
        return f"{self.bucket}/{self.project_id}/{self.run_id}"

    @property
    def cache_root(self) -> str:
        """Step cache prefix for this project."""
        return f"{self.bucket}/cache/{self.project_id}"

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "RunContext":
        e = os.environ if env is None else env
        bucket = _required(e, "ESSEDUM_STORAGE_BUCKET")
        if "://" not in bucket:
            bucket = f"s3://{bucket}"
        try:
            attempt = int(_required(e, "ESSEDUM_ATTEMPT"))
        except ValueError as exc:
            raise PermanentError("ESSEDUM_ATTEMPT must be an integer") from exc
        workspace = e.get("ESSEDUM_WORKSPACE") or "/workspace"
        return cls(
            run_id=_required(e, "ESSEDUM_RUN_ID"),
            attempt=attempt,
            project_id=_required(e, "ESSEDUM_PROJECT_ID"),
            bucket=bucket,
            storage_endpoint=e.get("ESSEDUM_STORAGE_ENDPOINT") or None,
            resume_from=e.get("ESSEDUM_RESUME_FROM") or None,
            callback_url=e.get("ESSEDUM_CALLBACK_URL") or None,
            callback_token=e.get("ESSEDUM_CALLBACK_TOKEN") or None,
            input_uri=e.get("ESSEDUM_INPUT_URI") or None,
            input_local=e.get("ESSEDUM_INPUT_LOCAL") or os.path.join(workspace, "inputs"),
            params=_json(e, "ESSEDUM_PARAMS", {}, dict),
            eval_gates=_json(e, "ESSEDUM_EVAL_GATES", [], list),
            workflow_ref=e.get("ESSEDUM_WORKFLOW") or None,
            image_digest=e.get("ESSEDUM_IMAGE_DIGEST") or "unknown",
            code_commit=e.get("ESSEDUM_CODE_COMMIT") or "unknown",
            workspace=workspace,
            spool_dir=e.get("ESSEDUM_SPOOL_DIR") or os.path.join(workspace, ".essedum"),
        )


def _required(e: Mapping[str, str], name: str) -> str:
    value = e.get(name)
    if not value:
        raise PermanentError(f"missing required environment variable {name}")
    return value


def _json(e: Mapping[str, str], name: str, default: Any, kind: type) -> Any:
    raw = e.get(name)
    if not raw:
        return default
    try:
        value = json.loads(raw)
    except ValueError as exc:
        raise PermanentError(f"{name} is not valid JSON") from exc
    if not isinstance(value, kind):
        raise PermanentError(f"{name} must be a JSON {kind.__name__}")
    return value

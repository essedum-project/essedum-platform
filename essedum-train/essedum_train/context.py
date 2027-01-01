"""Run context, read from the ESSEDUM_* environment variables that the executor puts on the pod."""
import json
import os
from dataclasses import dataclass, field


class ContextError(RuntimeError):
    pass


@dataclass(frozen=True)
class Context:
    run_id: str
    attempt: int
    project: str
    bucket: str
    output_uri: str          # s3://bucket/<project>/<run>/ : checkpoints go under ckpt/
    resume_from: str         # checkpoint URI to resume from, or ""
    callback_url: str        # ICIP events endpoint for this run
    callback_token: str      # per-run token, sent as X-Run-Token
    workdir: str             # local scratch and spool directory
    params: dict = field(default_factory=dict)  # template parameters (ESSEDUM_PARAMS, a JSON object)
    code_commit: str = ""    # ESSEDUM_CODE_COMMIT: part of the workflow cache key
    image_digest: str = ""   # ESSEDUM_IMAGE_DIGEST: part of the workflow cache key

    @property
    def output_prefix(self) -> str:
        """output_uri with a trailing slash: the run's root in object storage."""
        return self.output_uri if self.output_uri.endswith("/") else self.output_uri + "/"

    @classmethod
    def from_env(cls, env=None):
        e = os.environ if env is None else env

        def required(name):
            value = e.get(name, "").strip()
            if not value:
                raise ContextError(f"missing environment variable {name}")
            return value

        try:
            attempt = int(required("ESSEDUM_ATTEMPT"))
        except ValueError as exc:
            raise ContextError("ESSEDUM_ATTEMPT must be an integer") from exc
        try:
            params = json.loads(e.get("ESSEDUM_PARAMS", "").strip() or "{}")
        except ValueError as exc:
            raise ContextError("ESSEDUM_PARAMS must be JSON") from exc
        if not isinstance(params, dict):
            raise ContextError("ESSEDUM_PARAMS must be a JSON object")
        return cls(
            run_id=required("ESSEDUM_RUN_ID"),
            attempt=attempt,
            project=required("ESSEDUM_PROJECT"),
            bucket=required("ESSEDUM_STORAGE_BUCKET"),
            output_uri=required("ESSEDUM_OUTPUT_URI"),
            resume_from=e.get("ESSEDUM_RESUME_FROM", "").strip(),
            callback_url=required("ESSEDUM_CALLBACK_URL"),
            callback_token=required("ESSEDUM_CALLBACK_TOKEN"),
            workdir=e.get("ESSEDUM_WORKDIR", "/workspace").strip() or "/workspace",
            params=params,
            code_commit=e.get("ESSEDUM_CODE_COMMIT", "").strip(),
            image_digest=e.get("ESSEDUM_IMAGE_DIGEST", "").strip(),
        )

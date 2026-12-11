"""Run context, read from the ESSEDUM_* environment variables that the executor puts on the pod."""
import os
from dataclasses import dataclass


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
        )

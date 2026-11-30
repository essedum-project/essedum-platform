"""Entry point: `python -m essedum_train.run`.

Loads the workflow named by ESSEDUM_WORKFLOW ("module:attribute"), runs it, and maps
the outcome to an exit code the executor and ICIP understand:
  0 success, 42 permanent user error, 43 evaluation gate failed, 1 anything else.
"""
import importlib
import logging
import sys
from typing import Mapping, Optional

from .context import RunContext
from .errors import EXIT_OK, EXIT_RETRYABLE, EssedumError, PermanentError
from .runtime import Runtime, install, uninstall
from .workflow import Workflow

log = logging.getLogger("essedum_train")


def load_workflow(ref: Optional[str]) -> Workflow:
    if not ref or ":" not in ref:
        raise PermanentError("ESSEDUM_WORKFLOW must be 'module:attribute'")
    module_name, attr = ref.split(":", 1)
    try:
        wf = getattr(importlib.import_module(module_name), attr)
    except (ImportError, AttributeError) as exc:
        raise PermanentError(f"cannot load workflow '{ref}': {exc}") from exc
    if not isinstance(wf, Workflow):
        raise PermanentError(f"'{ref}' is not an essedum_train.Workflow")
    return wf


def main(env: Optional[Mapping[str, str]] = None) -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    rt: Optional[Runtime] = None
    code = EXIT_OK
    try:
        ctx = RunContext.from_env(env)
        logging.getLogger().addFilter(_RunIdFilter(ctx.run_id))
        rt = Runtime.build(ctx)
        install(rt)
        rt.events.post("RUN_STARTED", {"attempt": ctx.attempt})
        load_workflow(ctx.workflow_ref).run(rt)
        rt.checkpoint.wait()
    except EssedumError as exc:
        code = exc.exit_code
        log.error("run failed (exit %s): %s", code, exc)
    except Exception:  # noqa: BLE001 - anything unexpected is retryable
        code = EXIT_RETRYABLE
        log.exception("run failed with an unexpected error")
    finally:
        if rt is not None:
            _finish(rt, code)
        uninstall()
    return code


def _finish(rt: Runtime, code: int) -> None:
    try:
        rt.checkpoint.wait()
    except Exception:  # noqa: BLE001 - report, don't mask the exit code
        log.exception("final checkpoint upload failed")
    try:
        rt.metrics.close()
        rt.events.post("RUN_FINISHED", {"exitCode": code,
                                        "status": "SUCCEEDED" if code == EXIT_OK else "FAILED"})
        rt.events.drain()
    except Exception:  # noqa: BLE001
        log.exception("final event flush failed")


class _RunIdFilter(logging.Filter):
    """Adds the run id to every log line, so logs can be joined by run_uuid."""

    def __init__(self, run_id: str):
        super().__init__()
        self.run_id = run_id

    def filter(self, record: logging.LogRecord) -> bool:
        record.run_id = self.run_id
        return True


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

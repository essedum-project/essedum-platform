"""Entry point of the training pod:  python -m essedum_train.run <module>:<function>

Exit codes (design: Exit codes returned by essedum_train.run):
    0   success
    42  permanent user error (PermanentError): ICIP does not retry
    43  evaluation gate failed (EvaluationGateFailed): ICIP moves the run to NEEDS_REVIEW
    1   anything else: retryable. ICIP retries from the latest checkpoint.
"""
import importlib
import os
import sys
import traceback

from essedum_train.context import Context
from essedum_train.errors import EvaluationGateFailed, PermanentError
from essedum_train.session import Session
from essedum_train.storage import LocalStorage, S3Storage

EXIT_OK = 0
EXIT_RETRYABLE = 1
EXIT_PERMANENT = 42
EXIT_GATE_FAILED = 43


def _log(message):
    print(f"[essedum-train] {message}", file=sys.stderr, flush=True)


def default_storage():
    local_root = os.environ.get("ESSEDUM_LOCAL_STORAGE_ROOT")
    return LocalStorage(local_root) if local_root else S3Storage()


def load_callable(spec):
    module_name, sep, func_name = spec.partition(":")
    if not sep or not module_name or not func_name:
        raise PermanentError(f"entrypoint must look like module:function, got {spec!r}")
    try:
        module = importlib.import_module(module_name)
        func = getattr(module, func_name)
    except (ImportError, AttributeError) as exc:
        raise PermanentError(f"cannot load entrypoint {spec!r}: {exc}") from exc
    return func


def _close_quietly(session):
    """close() on a failure path: a failed last upload must not replace the exit code that is already decided."""
    try:
        session.close()
    except Exception as exc:
        _log(f"close failed: {exc}")


def run(train, ctx=None, storage=None, send=None, sleep=None, clock=None):
    """Runs train(session) and returns the exit code. Callers pass ctx/storage/send in tests."""
    try:
        ctx = ctx or Context.from_env()
        session = Session(ctx, storage or default_storage(), send=send, sleep=sleep, clock=clock)
    except Exception as exc:  # misconfigured pod: not something a retry fixes
        _log(f"setup failed: {exc}")
        return EXIT_PERMANENT
    try:
        train(session)
        session.close()
        return EXIT_OK
    except PermanentError as exc:
        _log(f"permanent error: {exc}")
        session.log(f"permanent error: {exc}")
        _close_quietly(session)
        return EXIT_PERMANENT
    except EvaluationGateFailed as exc:
        _log(str(exc))
        session.log(str(exc))
        _close_quietly(session)
        return EXIT_GATE_FAILED
    except Exception:
        trace = traceback.format_exc()
        _log("training failed (retryable):\n" + trace)
        session.log("training failed (retryable):\n" + trace)
        _close_quietly(session)
        return EXIT_RETRYABLE


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        _log("usage: python -m essedum_train.run <module>:<function>")
        return EXIT_PERMANENT
    try:
        train = load_callable(argv[0])
    except PermanentError as exc:
        _log(str(exc))
        return EXIT_PERMANENT
    return run(train)


if __name__ == "__main__":
    sys.exit(main())

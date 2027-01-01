"""Entry point of the training pod:  python -m essedum_train.run <module>:<function>

Exit codes (design: Exit codes returned by essedum_train.run):
    0   success
    42  permanent user error (PermanentError): ICIP does not retry
    43  evaluation gate failed (EvaluationGateFailed): ICIP moves the run to NEEDS_REVIEW
    44  storage is full (bucket or disk): ICIP does not retry. Free or enlarge the storage, then resubmit
    1   anything else: retryable. ICIP retries from the latest checkpoint.
"""
import errno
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
EXIT_STORAGE_FULL = 44

# How a full store shows up. MinIO reports a full volume as a generic 500 InternalError whose message ends in
# `cause(no space left on device)`, so the text is the only reliable signal there; XMinioStorageFull is its
# explicit code. A full local disk (LocalStorage, the workspace) raises OSError(ENOSPC).
_STORAGE_FULL_TEXT = "no space left on device"
_STORAGE_FULL_CODES = frozenset({"XMinioStorageFull"})


def _log(message):
    print(f"[essedum-train] {message}", file=sys.stderr, flush=True)


def _is_storage_full(exc):
    """True when exc, or any exception it wraps (__cause__ / __context__), is a full-bucket or full-disk error.

    The chain matters: a background checkpoint upload fails in a thread and is re-raised later as
    `CheckpointError(...) from error`, so the S3 error is only the cause of what run() catches.
    """
    seen = set()
    pending = [exc]
    while pending:
        current = pending.pop()
        if current is None or id(current) in seen:  # a cycle in the chain must not loop forever
            continue
        seen.add(id(current))
        if isinstance(current, OSError) and current.errno == errno.ENOSPC:
            return True
        response = getattr(current, "response", None)  # botocore ClientError
        error = response.get("Error") if isinstance(response, dict) else None
        if isinstance(error, dict):
            if error.get("Code") in _STORAGE_FULL_CODES:
                return True
            if _STORAGE_FULL_TEXT in str(error.get("Message", "")).lower():
                return True
        if isinstance(current, OSError) or isinstance(response, dict):
            if _STORAGE_FULL_TEXT in str(current).lower():
                return True
        pending.extend((current.__cause__, current.__context__))
    return False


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
    except Exception as exc:
        if _is_storage_full(exc):
            # A retry hits the same full store: the checkpoint it resumes from is the very write that failed.
            trace = traceback.format_exc()
            message = ("permanent error: storage is full. Free space in the bucket or enlarge the volume, then "
                       f"resubmit. Cause: {type(exc).__name__}: {str(exc)[:300]}")
            _log(message + "\n" + trace)
            try:
                session.log(message)  # a local file: it fails too when the local disk is the full one
            except Exception as log_exc:
                _log(f"could not write the attempt log: {log_exc}")
            _close_quietly(session)
            return EXIT_STORAGE_FULL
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

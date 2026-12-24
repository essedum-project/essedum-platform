"""Execute a saved pipeline snapshot. SCRIPT runs __main__; SDK calls the selected function(session)."""
import importlib.util
import os
from pathlib import Path
import runpy
import sys
import traceback

from essedum_train.errors import EvaluationGateFailed, PermanentError

training = importlib.import_module("essedum_train.run")


def pipeline_file(root, entrypoint):
    relative = entrypoint.split(":")[0]
    if (not relative or relative.startswith("/") or "\\" in relative
            or any(p in ("", ".", "..") for p in relative.split("/"))):
        raise PermanentError("Pipeline entrypoint must be a relative Python file")
    target = (root / relative).resolve()
    if not target.is_relative_to(root.resolve()) or target.suffix != ".py" or not target.is_file():
        raise PermanentError(f"Pipeline entrypoint is not a staged Python file: {relative}")
    return target


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2 or args[0] not in ("SCRIPT", "SDK"):
        training._log("usage: python -m essedum_train.pipeline SCRIPT|SDK path/to/train.py[:function]")
        return training.EXIT_PERMANENT
    mode, entrypoint = args
    root = (Path(os.environ.get("ESSEDUM_WORKDIR", "/workspace")) / "code").resolve()
    old_cwd, old_path, old_argv = Path.cwd(), sys.path[:], sys.argv[:]
    module_name, previous_module = None, None
    try:
        target = pipeline_file(root, entrypoint)
        os.chdir(root)
        sys.path[:0] = [str(target.parent), str(root.resolve())]
        sys.argv = [str(target)]
        if mode == "SCRIPT":
            if ":" in entrypoint:
                raise PermanentError("SCRIPT mode expects a .py file, not a function")
            if os.environ.get("ESSEDUM_RESUME_FROM"):
                raise PermanentError("Plain scripts cannot restore a training checkpoint; use SDK mode")
            training._log("SCRIPT mode: parameters are in ESSEDUM_PARAMS; dataset is at ESSEDUM_DATASET_PATH. "
                          "Retries restart the script; checkpoint resume requires SDK mode.")
            runpy.run_path(str(target), run_name="__main__")
            return training.EXIT_OK
        parts = entrypoint.split(":")
        if len(parts) != 2 or not parts[1].isidentifier():
            raise PermanentError("SDK mode expects path/to/train.py:function")
        module_parts = target.relative_to(root).with_suffix("").parts
        module_name = ".".join(module_parts) if len(module_parts) > 1 and all(
            part.isidentifier() for part in module_parts) else "_essedum_pipeline"
        if target.name == "__init__.py" and module_name != "_essedum_pipeline":
            module_name = module_name.removesuffix(".__init__")
        previous_module = sys.modules.get(module_name)
        spec = importlib.util.spec_from_file_location(module_name, target)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        train = getattr(module, parts[1], None)
        if not callable(train):
            raise PermanentError(f"Pipeline function {parts[1]} is missing or not callable")

        def invoke(session):
            try:
                train(session)
            except SystemExit as exc:
                if exc.code is None or exc.code == 0:
                    return
                if exc.code == training.EXIT_PERMANENT:
                    raise PermanentError("Pipeline exited with code 42") from exc
                if exc.code == training.EXIT_GATE_FAILED:
                    raise EvaluationGateFailed("Pipeline exited with code 43") from exc
                raise RuntimeError(f"Pipeline exited with code {exc.code}") from exc

        return training.run(invoke)
    except PermanentError as exc:
        training._log(str(exc))
        return training.EXIT_PERMANENT
    except SystemExit as exc:
        if exc.code is None:
            return training.EXIT_OK
        if isinstance(exc.code, int):
            return exc.code
        training._log(str(exc.code))
        return training.EXIT_RETRYABLE
    except Exception:
        training._log("Pipeline execution failed:\n" + traceback.format_exc())
        return training.EXIT_RETRYABLE
    finally:
        os.chdir(old_cwd)
        sys.path[:] = old_path
        sys.argv = old_argv
        if module_name is not None:
            if previous_module is None:
                sys.modules.pop(module_name, None)
            else:
                sys.modules[module_name] = previous_module


if __name__ == "__main__":
    sys.exit(main())

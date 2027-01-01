"""Cache keys for workflow steps (design: cache key).

A step's key is the SHA-256 of its canonical JSON: step name, source hash, code commit, image digest, the template
parameters the step uses, and its step inputs. Artifacts enter the key by manifest digest, so no file bytes are read.
A cached step is recorded at cache/<project>/<key>/MANIFEST.json, written last. It points at the step output in the
run that produced it (steps/<step>/output/), so the output is stored once.
"""
import hashlib
import inspect
import json

from pydantic import BaseModel

from essedum_train.artifact import Artifact

OUTPUT_NAME = "OUTPUT.json"      # the typed output value, inside steps/<step>/output/
MANIFEST_NAME = "MANIFEST.json"  # the cache pointer and the step completion record


def plain(value):
    """JSON-ready form of a step value. An Artifact counts by its manifest digest, not by its path or bytes."""
    if isinstance(value, Artifact):
        return {"artifact": value.digest}
    if isinstance(value, BaseModel):
        return {name: plain(getattr(value, name)) for name in type(value).model_fields}
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    return value


def canonical_json(data) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def source_hash(fn) -> str:
    try:
        source = inspect.getsource(fn)
    except (OSError, TypeError):  # no source file (interactive or generated code): fall back to the bytecode
        source = fn.__code__.co_code.hex()
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


def cache_key(step_name, source, commit, image, params, inputs) -> str:
    """params: the template parameters this step binds. inputs: {name: value} for the outputs it consumes."""
    body = {"step": step_name, "source": source, "commit": commit, "image": image,
            "params": plain(params), "inputs": plain(inputs)}
    return hashlib.sha256(canonical_json(body)).hexdigest()

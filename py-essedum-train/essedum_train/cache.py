"""Step cache: reuse a step's recorded output when every input is unchanged."""
import inspect
import json
from typing import Any, Callable, Dict, Optional

from . import manifest as mf
from .storage import Store


def source_hash(fn: Callable) -> str:
    try:
        src = inspect.getsource(fn)
    except (OSError, TypeError):
        src = fn.__code__.co_code.hex()
    return mf.sha256_bytes(src.encode())


def cache_key(step: str, source: str, commit: str, image: str, inputs: Dict[str, Any]) -> str:
    """SHA-256 over the canonical JSON of everything that can change the output."""
    payload = {"step": step, "source": source, "commit": commit, "image": image, "inputs": inputs}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return mf.sha256_bytes(canonical.encode())


class StepCache:
    def __init__(self, root: Store):
        self.root = root

    def lookup(self, key: str) -> Optional[Dict[str, Any]]:
        try:
            raw = self.root.child(key).get_bytes(mf.MANIFEST)
        except FileNotFoundError:
            return None
        return json.loads(raw)

    def put(self, key: str, output_uri: str, producer_run_id: str) -> None:
        entry = {"outputUri": output_uri, "producerRunId": producer_run_id}
        self.root.child(key).put_bytes(json.dumps(entry, sort_keys=True).encode(), mf.MANIFEST)

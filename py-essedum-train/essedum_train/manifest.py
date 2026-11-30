"""Manifests: per-file SHA-256 and size, written last so a missing manifest means incomplete."""
import hashlib
import json
import os
from typing import Any, Dict

MANIFEST = "MANIFEST.json"
VERSION = 1


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build(local_dir: str, meta: Dict[str, Any]) -> Dict[str, Any]:
    files = []
    for root, _, names in os.walk(local_dir):
        for name in names:
            full = os.path.join(root, name)
            rel = os.path.relpath(full, local_dir).replace(os.sep, "/")
            if rel == MANIFEST:
                continue
            files.append({"path": rel, "size": os.path.getsize(full), "sha256": sha256_file(full)})
    files.sort(key=lambda f: f["path"])
    return {"version": VERSION, **meta, "files": files}


def serialize(manifest: Dict[str, Any]) -> bytes:
    return (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode()

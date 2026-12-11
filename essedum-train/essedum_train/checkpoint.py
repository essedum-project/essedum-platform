"""Checkpoints with manifests (design: Durability).

Layout under the run's output prefix:
    <output_uri>ckpt/<step zero-padded to 9>/<file>...   the state files
    <output_uri>ckpt/<step>/MANIFEST.json                 written LAST

A checkpoint is valid only when its MANIFEST.json exists and every file it lists has the recorded size and SHA-256.
Anything else (an interrupted save, a corrupted file) is ignored when choosing what to resume from.
"""
import hashlib
import json
from datetime import datetime, timezone

from essedum_train.context import Context
from essedum_train.events import EventClient

MANIFEST = "MANIFEST.json"
STEP_WIDTH = 9


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class CheckpointError(RuntimeError):
    pass


class Checkpointer:
    def __init__(self, ctx: Context, storage, events: EventClient):
        self.ctx = ctx
        self.storage = storage
        self.events = events

    @property
    def root(self) -> str:
        base = self.ctx.output_uri if self.ctx.output_uri.endswith("/") else self.ctx.output_uri + "/"
        return base + "ckpt/"

    def step_uri(self, step: int) -> str:
        return f"{self.root}{step:0{STEP_WIDTH}d}/"

    def save(self, files: dict, step: int, metrics: dict = None, epoch: int = None) -> str:
        """Writes the state files, then the manifest, then reports CHECKPOINT_SAVED to ICIP.

        files: {file name: bytes}. Returns the checkpoint URI.
        """
        if not files:
            raise CheckpointError("a checkpoint needs at least one file")
        uri = self.step_uri(step)
        entries = []
        for name in sorted(files):
            data = files[name]
            if not isinstance(data, (bytes, bytearray)):
                raise CheckpointError(f"file {name!r} must be bytes")
            self.storage.put_bytes(uri + name, bytes(data))
            entries.append({"name": name, "size": len(data), "sha256": sha256(bytes(data))})
        manifest = {
            "step": step,
            "epoch": epoch,
            "metrics": metrics or {},
            "files": entries,
            "createdAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        manifest_bytes = json.dumps(manifest, sort_keys=True).encode("utf-8")
        self.storage.put_bytes(uri + MANIFEST, manifest_bytes)  # last: makes the checkpoint valid
        self.events.post("CHECKPOINT_SAVED", {
            "step": step,
            "uri": uri,
            "manifestSha256": sha256(manifest_bytes),
            "metrics": metrics or {},
            "epoch": epoch,
            "sizeBytes": sum(e["size"] for e in entries),
        }, key=f"{self.ctx.run_id}:{self.ctx.attempt}:ckpt:{step}")
        return uri

    def read_manifest(self, uri: str):
        """Returns the manifest when the checkpoint is valid, otherwise None."""
        if not uri.endswith("/"):
            uri += "/"
        if not self.storage.exists(uri + MANIFEST):
            return None
        try:
            manifest = json.loads(self.storage.get_bytes(uri + MANIFEST).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        for entry in manifest.get("files", []):
            try:
                data = self.storage.get_bytes(uri + entry["name"])
            except Exception:
                return None
            if len(data) != entry["size"] or sha256(data) != entry["sha256"]:
                return None
        return manifest

    def latest(self):
        """The newest valid checkpoint as (uri, manifest), or None."""
        steps = sorted((int(n) for n in self.storage.list_children(self.root) if n.isdigit()), reverse=True)
        for step in steps:
            uri = self.step_uri(step)
            manifest = self.read_manifest(uri)
            if manifest is not None:
                return uri, manifest
        return None

    def load(self, uri: str) -> dict:
        """Reads a valid checkpoint: {file name: bytes}. Raises CheckpointError when it is invalid."""
        if not uri.endswith("/"):
            uri += "/"
        manifest = self.read_manifest(uri)
        if manifest is None:
            raise CheckpointError(f"checkpoint is missing or invalid: {uri}")
        return {e["name"]: self.storage.get_bytes(uri + e["name"]) for e in manifest["files"]}

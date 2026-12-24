"""Checkpoints with manifests (design: Durability).

Layout under the run's output prefix:
    <output_uri>ckpt/<step zero-padded to 9>/<file>...   the state files
    <output_uri>ckpt/<step>/MANIFEST.json                 written LAST

Uploads run in a background thread (save_async) with at most one checkpoint in flight: the next save blocks until the
previous one finishes, and a failed upload is raised from that next save or from wait().

A checkpoint is valid only when its MANIFEST.json exists and every file it lists has the recorded size and SHA-256.
Anything else (an interrupted save, a corrupted file) is ignored when choosing what to resume from.
"""
import hashlib
import json
import threading
from datetime import datetime, timezone

from essedum_train.context import Context
from essedum_train.events import EventClient

MANIFEST = "MANIFEST.json"
STEP_WIDTH = 9


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class CheckpointError(RuntimeError):
    pass


def write_with_manifest(storage, uri: str, files: dict, extra: dict = None):
    """Writes every file under uri, then MANIFEST.json last (names, sizes, SHA-256). Returns (manifest, manifest bytes)."""
    entries = []
    for name in sorted(files):
        data = files[name]
        storage.put_bytes(uri + name, data)
        entries.append({"name": name, "size": len(data), "sha256": sha256(data)})
    manifest = dict(extra or {})
    manifest["files"] = entries
    manifest["createdAt"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    manifest_bytes = json.dumps(manifest, sort_keys=True).encode("utf-8")
    storage.put_bytes(uri + MANIFEST, manifest_bytes)  # last: makes the set valid
    return manifest, manifest_bytes


def snapshot_files(files: dict) -> dict:
    """Validates {name: bytes} and returns an immutable copy, so the caller may reuse its buffers after save returns."""
    if not files:
        raise CheckpointError("a checkpoint needs at least one file")
    snap = {}
    for name, data in files.items():
        if not isinstance(data, (bytes, bytearray)):
            raise CheckpointError(f"file {name!r} must be bytes")
        snap[name] = bytes(data)
    return snap


class Checkpointer:
    def __init__(self, ctx: Context, storage, events: EventClient):
        self.ctx = ctx
        self.storage = storage
        self.events = events
        self._thread = None
        self._error = None
        self.last_uri = None  # the newest checkpoint this attempt saved or resumed from (lineage target of evaluation)

    @property
    def root(self) -> str:
        return self.ctx.output_prefix + "ckpt/"

    def step_uri(self, step: int) -> str:
        return f"{self.root}{step:0{STEP_WIDTH}d}/"

    def save(self, files: dict, step: int, metrics: dict = None, epoch: int = None) -> str:
        """Writes the state files, then the manifest, then reports CHECKPOINT_SAVED to ICIP. Blocks until done.

        files: {file name: bytes}. Returns the checkpoint URI. Waits for any background save first, so saves stay ordered.
        """
        snap = snapshot_files(files)
        self.wait()
        return self._save(snap, step, metrics, epoch)

    def _save(self, files: dict, step: int, metrics, epoch) -> str:
        uri = self.step_uri(step)
        manifest, manifest_bytes = write_with_manifest(
            self.storage, uri, files, {"step": step, "epoch": epoch, "metrics": metrics or {}})
        self.events.post("CHECKPOINT_SAVED", {
            "step": step,
            "uri": uri,
            "manifestSha256": sha256(manifest_bytes),
            "metrics": metrics or {},
            "epoch": epoch,
            "sizeBytes": sum(e["size"] for e in manifest["files"]),
        }, key=f"{self.ctx.run_id}:{self.ctx.attempt}:ckpt:{step}")
        self.last_uri = uri
        self.events.lineage("RUN", self.ctx.run_id, "CHECKPOINT", uri, "PRODUCED")
        return uri

    def save_async(self, files: dict, step: int, metrics: dict = None, epoch: int = None) -> str:
        """Like save, but uploads in a background thread so training continues.

        At most one checkpoint is in flight: this call first waits for the previous one (and raises its error, if it
        failed). Returns the URI the checkpoint will have.
        """
        snap = snapshot_files(files)
        self.wait()

        def work():
            try:
                self._save(snap, step, metrics, epoch)
            except BaseException as exc:  # raised by the next wait()
                self._error = exc

        self._thread = threading.Thread(target=work, name=f"checkpoint-{step}", daemon=False)
        self._thread.start()
        return self.step_uri(step)

    def wait(self):
        """Blocks until the in-flight checkpoint (if any) is stored. Raises CheckpointError once if its upload failed."""
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join()
        error, self._error = self._error, None
        if error is not None:
            raise CheckpointError(f"checkpoint upload failed: {error}") from error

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

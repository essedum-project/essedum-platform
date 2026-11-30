"""Checkpoints: atomic writes to object storage, background upload, resume.

Layout under the run prefix:
  ckpt/000012000/<name>.pt ... rng_state.pt, MANIFEST.json (written last)

A checkpoint without a manifest is incomplete and ignored.
"""
import json
import logging
import os
import pickle
import random
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from . import lineage
from . import manifest as mf
from . import runtime as _rt
from .errors import CheckpointError
from .events import utc_now
from .storage import Store

log = logging.getLogger("essedum_train.checkpoint")
RNG = "rng_state"


@dataclass
class CheckpointInfo:
    step: int
    uri: str
    manifest_sha256: str
    metrics: Dict[str, Any] = field(default_factory=dict)
    is_best: bool = False


def _dump(obj: Any, path: str) -> None:
    with open(path, "wb") as f:
        pickle.dump(obj, f, protocol=pickle.HIGHEST_PROTOCOL)


def _load(path: str) -> Any:
    with open(path, "rb") as f:
        return pickle.load(f)


def _rng_state() -> Dict[str, Any]:
    state: Dict[str, Any] = {"python": random.getstate()}
    try:
        import numpy as np
        state["numpy"] = np.random.get_state()
    except ImportError:
        pass
    return state


def _restore_rng(state: Dict[str, Any]) -> None:
    random.setstate(state["python"])
    if "numpy" in state:
        try:
            import numpy as np
            np.random.set_state(state["numpy"])
        except ImportError:
            log.warning("checkpoint has numpy RNG state but numpy is not installed")


class CheckpointManager:
    def __init__(self, run_store: Store, events: Any, storage_options: Optional[Dict] = None):
        self.run = run_store
        self._events = events
        self._opts = storage_options or {}
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="essedum-ckpt")
        self._pending = None

    def save(self, state: Dict[str, Any], step: int, metrics: Optional[Dict] = None,
             is_best: bool = False) -> str:
        """Snapshot `state` now (synchronously), then upload in the background.

        At most one checkpoint is in flight: this call waits for the previous one first,
        and re-raises its error if it failed.
        """
        if RNG in state:
            raise CheckpointError(f"'{RNG}' is a reserved checkpoint name")
        self.wait()
        tmp = tempfile.mkdtemp(prefix=f"essedum-ckpt-{step}-")
        try:
            for name, obj in state.items():
                _dump(obj, os.path.join(tmp, f"{name}.pt"))
            _dump(_rng_state(), os.path.join(tmp, f"{RNG}.pt"))
        except Exception:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        return self._submit(tmp, int(step), metrics or {}, is_best)

    def save_directory(self, local_dir: str, step: int, metrics: Optional[Dict] = None,
                       is_best: bool = False) -> str:
        """Checkpoint an existing directory (e.g. a Hugging Face Trainer checkpoint)."""
        self.wait()
        tmp = tempfile.mkdtemp(prefix=f"essedum-ckpt-{step}-")
        shutil.copytree(local_dir, tmp, dirs_exist_ok=True)
        return self._submit(tmp, int(step), metrics or {}, is_best)

    def wait(self) -> None:
        pending, self._pending = self._pending, None
        if pending is not None:
            pending.result()  # re-raises upload errors

    def latest(self) -> Optional[CheckpointInfo]:
        steps = sorted((int(n) for n in self.run.ls_names("ckpt") if n.isdigit()), reverse=True)
        for step in steps:
            info = self._valid(step)
            if info is not None:
                return info
        return None

    def load(self, uri: str) -> Dict[str, Any]:
        """Restore every .pt object in a checkpoint and the RNG state. Returns name -> object."""
        store = Store.open(uri, self._opts)
        m = json.loads(store.get_bytes(mf.MANIFEST))
        out: Dict[str, Any] = {}
        with tempfile.TemporaryDirectory(prefix="essedum-load-") as tmp:
            for entry in m["files"]:
                local = os.path.join(tmp, entry["path"])
                store.get_file(entry["path"], local)
                if mf.sha256_file(local) != entry["sha256"]:
                    raise CheckpointError(f"checksum mismatch for {entry['path']} in {uri}")
                name = entry["path"]
                if name == f"{RNG}.pt":
                    _restore_rng(_load(local))
                elif name.endswith(".pt") and "/" not in name:
                    out[name[:-3]] = _load(local)
        return out

    def download_latest(self, dest_dir: str) -> Optional[CheckpointInfo]:
        """Download the newest valid checkpoint as plain files (for Hugging Face resume)."""
        info = self.latest()
        if info is None:
            return None
        store = Store.open(info.uri, self._opts)
        os.makedirs(dest_dir, exist_ok=True)
        store.download_tree("", dest_dir)
        with open(os.path.join(dest_dir, mf.MANIFEST), "rb") as f:
            m = json.loads(f.read())
        for entry in m["files"]:
            if mf.sha256_file(os.path.join(dest_dir, entry["path"])) != entry["sha256"]:
                raise CheckpointError(f"checksum mismatch for {entry['path']}")
        return info

    # ---- internals -----------------------------------------------------
    def _submit(self, tmp: str, step: int, metrics: Dict, is_best: bool) -> str:
        rel = f"ckpt/{step:09d}"
        self._pending = self._pool.submit(self._upload, tmp, rel, step, metrics, is_best)
        return self.run.child(rel).uri + "/"

    def _upload(self, tmp: str, rel: str, step: int, metrics: Dict, is_best: bool) -> None:
        try:
            dest = self.run.child(rel)
            m = mf.build(tmp, {"kind": "checkpoint", "step": step, "metrics": metrics,
                               "isBest": is_best, "createdAt": utc_now()})
            for entry in m["files"]:
                dest.put_file(os.path.join(tmp, entry["path"]), entry["path"])
            raw = mf.serialize(m)
            dest.put_bytes(raw, mf.MANIFEST)  # last: its presence makes the checkpoint valid
            uri = dest.uri + "/"
            self._events.post(
                "CHECKPOINT_SAVED",
                {"step": step, "uri": uri, "manifestSha256": mf.sha256_bytes(raw),
                 "metrics": metrics, "isBest": is_best},
                key=self._events.key("ckpt", step))
            run_node = lineage.node("RUN", self._events.run_id)
            ckpt_node = lineage.node("CHECKPOINT", uri)
            lineage.emit(self._events, [run_node, ckpt_node],
                         [lineage.edge(run_node, ckpt_node, "PRODUCED")])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _valid(self, step: int) -> Optional[CheckpointInfo]:
        rel = f"ckpt/{step:09d}"
        try:
            raw = self.run.get_bytes(f"{rel}/{mf.MANIFEST}")
            m = json.loads(raw)
        except (FileNotFoundError, ValueError):
            return None
        store = self.run.child(rel)
        for entry in m.get("files", []):
            if not store.exists(entry["path"]) or store.size(entry["path"]) != entry["size"]:
                return None
        return CheckpointInfo(step=int(m["step"]), uri=store.uri + "/",
                              manifest_sha256=mf.sha256_bytes(raw),
                              metrics=m.get("metrics", {}), is_best=bool(m.get("isBest")))


# ---- module-level API used by training code -------------------------------

def _mgr() -> CheckpointManager:
    return _rt.current().checkpoint


def save(state: Dict[str, Any], step: int, metrics: Optional[Dict] = None,
         is_best: bool = False) -> str:
    return _mgr().save(state, step, metrics, is_best)


def save_directory(local_dir: str, step: int, metrics: Optional[Dict] = None,
                   is_best: bool = False) -> str:
    return _mgr().save_directory(local_dir, step, metrics, is_best)


def latest() -> Optional[CheckpointInfo]:
    return _mgr().latest()


def load(uri: str) -> Dict[str, Any]:
    return _mgr().load(uri)


def download_latest(dest_dir: str) -> Optional[CheckpointInfo]:
    return _mgr().download_latest(dest_dir)

"""The per-process run state that module-level SDK calls (checkpoint, log_metric,
evaluate, Artifact.from_dir) read from."""
import os
import time
from typing import Any, Dict, Optional

from . import manifest as mf
from .artifact import Artifact
from .cache import StepCache
from .context import RunContext
from .errors import PermanentError
from .events import EventSink
from .metrics import MetricBuffer
from .storage import Store

_current: Optional["Runtime"] = None


class Runtime:
    def __init__(self, ctx: RunContext, storage_options: Dict[str, Any], events: Any,
                 run: Store, cache: StepCache, metrics: Any, checkpoint: Any):
        self.ctx = ctx
        self.storage_options = storage_options
        self.events = events
        self.run = run
        self.cache = cache
        self.metrics = metrics
        self.checkpoint = checkpoint
        self.current_step: Optional[str] = None
        self._input: Optional[Artifact] = None

    @classmethod
    def build(cls, ctx: RunContext, http: Any = None, sleep: Any = time.sleep,
              background_metrics: bool = True) -> "Runtime":
        from .checkpoint import CheckpointManager
        opts: Dict[str, Any] = {}
        if ctx.storage_endpoint and ctx.bucket.startswith("s3://"):
            opts = {"client_kwargs": {"endpoint_url": ctx.storage_endpoint}}
        events = EventSink(
            ctx.run_id, ctx.attempt, url=ctx.callback_url, token=ctx.callback_token,
            spool_path=os.path.join(ctx.spool_dir, "events.jsonl"), http=http, sleep=sleep)
        run = Store.open(ctx.run_root, opts)
        cache = StepCache(Store.open(ctx.cache_root, opts))
        metrics = MetricBuffer(events, background=background_metrics)
        checkpoint = CheckpointManager(run, events, opts)
        return cls(ctx, opts, events, run, cache, metrics, checkpoint)

    def open(self, uri: str) -> Store:
        return Store.open(uri, self.storage_options)

    def step_local_dir(self, name: str) -> str:
        if not self.current_step:
            raise PermanentError("Artifact.from_dir() may only be called inside a step")
        path = os.path.join(self.ctx.workspace, "steps", self.current_step, name)
        os.makedirs(path, exist_ok=True)
        return path

    def input_artifact(self) -> Optional[Artifact]:
        if not self.ctx.input_uri:
            return None
        if self._input is None:
            local = self.ctx.input_local if (self.ctx.input_local
                                             and os.path.isdir(self.ctx.input_local)) else None
            sha = None
            if local and os.path.exists(os.path.join(local, mf.MANIFEST)):
                with open(os.path.join(local, mf.MANIFEST), "rb") as f:
                    sha = mf.sha256_bytes(f.read())
            self._input = Artifact(uri=self.ctx.input_uri, sha256=sha, local=local)
        return self._input


def install(rt: Runtime) -> None:
    global _current
    _current = rt


def uninstall() -> None:
    global _current
    _current = None


def current() -> Runtime:
    if _current is None:
        raise RuntimeError("essedum_train used outside a training run; run it via essedum_train.run")
    return _current

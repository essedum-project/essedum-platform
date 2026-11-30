"""Shared fixtures: an in-memory object store, a fake event sink, and runtime builders."""
import os
import uuid
from typing import Any, Dict, List, Optional

from essedum_train.cache import StepCache
from essedum_train.checkpoint import CheckpointManager
from essedum_train.context import RunContext
from essedum_train.metrics import MetricBuffer
from essedum_train.runtime import Runtime
from essedum_train.storage import Store


class FakeEvents:
    """Records posts instead of sending them."""

    def __init__(self, run_id: str = "8f6c1a2b", attempt: int = 1):
        self.run_id = run_id
        self.attempt = attempt
        self.sent: List[Dict[str, Any]] = []
        self._seq = 0

    def key(self, kind: str, suffix: Any) -> str:
        return f"{self.run_id}:{self.attempt}:{kind}:{suffix}"

    def next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def post(self, type_: str, payload: Dict[str, Any], key: Optional[str] = None) -> bool:
        self.sent.append({"type": type_, "payload": payload, "key": key})
        return True

    def drain(self) -> int:
        return 0

    def of(self, type_: str) -> List[Dict[str, Any]]:
        return [e for e in self.sent if e["type"] == type_]


def new_bucket() -> str:
    return f"memory://essedum-test-{uuid.uuid4().hex}"


def make_runtime(bucket: str, workspace: str, run_id: str = "8f6c1a2b", attempt: int = 1,
                 params: Optional[Dict[str, Any]] = None, resume_from: Optional[str] = None,
                 input_uri: Optional[str] = None, eval_gates: Optional[List[Dict]] = None,
                 events: Optional[FakeEvents] = None) -> Runtime:
    ctx = RunContext(
        run_id=run_id, attempt=attempt, project_id="42", bucket=bucket,
        resume_from=resume_from, input_uri=input_uri,
        input_local=os.path.join(workspace, "inputs"),
        params=params or {}, eval_gates=eval_gates or [],
        workspace=workspace, spool_dir=os.path.join(workspace, ".spool"))
    events = events or FakeEvents(run_id, attempt)
    run = Store.open(ctx.run_root)
    cache = StepCache(Store.open(ctx.cache_root))
    metrics = MetricBuffer(events, background=False)
    return Runtime(ctx, {}, events, run, cache, metrics, CheckpointManager(run, events))

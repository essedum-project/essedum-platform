"""Session: what user training code uses. Built by run(), so the context, storage and events are wired once.

    def train(session):
        state = session.resume_state()          # None on a first attempt
        start = state.step + 1 if state else 0
        for step in range(start, total_steps):
            loss = train_one_step()
            session.log_metric("loss", loss, step)
            if step % 500 == 0:
                session.save_checkpoint({"model.bin": model_bytes, "optim.bin": optim_bytes}, step=step,
                                        metrics={"loss": loss})
        session.report_evaluation({"accuracy": 0.93}, passed=True)
"""
from collections import namedtuple

from essedum_train.checkpoint import Checkpointer
from essedum_train.context import Context
from essedum_train.errors import EvaluationGateFailed
from essedum_train.events import EventClient
from essedum_train.metrics import MetricLogger

Resume = namedtuple("Resume", "uri step files")


class Session:
    def __init__(self, ctx: Context, storage, send=None, sleep=None, clock=None):
        self.ctx = ctx
        self.storage = storage
        ev_kwargs = {}
        if sleep is not None:
            ev_kwargs["sleep"] = sleep
        self.events = EventClient(ctx, send=send, **ev_kwargs)
        self.metrics = MetricLogger(self.events, **({"clock": clock} if clock else {}))
        self.checkpoints = Checkpointer(ctx, storage, self.events)

    def log_metric(self, name: str, value, step: int):
        self.metrics.log(name, value, step)

    def save_checkpoint(self, files: dict, step: int, metrics: dict = None, epoch: int = None) -> str:
        # Flush buffered metrics first so the metric points up to this checkpoint reach ICIP before it.
        self.metrics.flush()
        return self.checkpoints.save(files, step=step, metrics=metrics, epoch=epoch)

    def resume_state(self):
        """The checkpoint to continue from: the one ICIP named (ESSEDUM_RESUME_FROM) if it is valid, else the newest valid one."""
        if self.ctx.resume_from:
            manifest = self.checkpoints.read_manifest(self.ctx.resume_from)
            if manifest is not None:
                uri = self.ctx.resume_from if self.ctx.resume_from.endswith("/") else self.ctx.resume_from + "/"
                return Resume(uri, int(manifest["step"]), self.checkpoints.load(uri))
        found = self.checkpoints.latest()
        if found is None:
            return None
        uri, manifest = found
        return Resume(uri, int(manifest["step"]), self.checkpoints.load(uri))

    def report_evaluation(self, metrics: dict, passed: bool):
        """Posts the evaluation result. ICIP's promotion gate reads payload.passed. A failed gate ends the run with exit 43."""
        self.metrics.flush()
        self.events.post("EVALUATION", {"passed": bool(passed), "metrics": metrics})
        if not passed:
            raise EvaluationGateFailed(f"evaluation gate failed: {metrics}")

    def close(self):
        self.metrics.flush()
        self.events.flush_spool()

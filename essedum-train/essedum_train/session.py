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

Checkpoints upload in the background (one in flight at a time). close() waits for the last one, so run() never
reports success before the final checkpoint is stored. save_training_state / restore_training_state wrap the fixed
file set of essedum_train.state (model.safetensors, optimizer.pt, rng_state.pt).

Other run outputs, all under the run's output prefix: inputs/manifest.json (record_inputs), model/ (save_model),
eval/report.json (report_evaluation), logs/attempt-N.log (log).
"""
import json
import os
from collections import namedtuple
from datetime import datetime, timezone

from essedum_train import state as train_state
from essedum_train.checkpoint import Checkpointer, snapshot_files, write_with_manifest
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

    def save_checkpoint(self, files: dict, step: int, metrics: dict = None, epoch: int = None, wait: bool = False) -> str:
        """Saves {file name: bytes} as the checkpoint for step. Uploads in the background unless wait=True.

        Blocks first if the previous checkpoint is still uploading, and raises its error if that upload failed.
        """
        # Flush buffered metrics first so the metric points up to this checkpoint reach ICIP before it.
        self.metrics.flush()
        if wait:
            return self.checkpoints.save(files, step=step, metrics=metrics, epoch=epoch)
        return self.checkpoints.save_async(files, step=step, metrics=metrics, epoch=epoch)

    def wait_for_checkpoint(self):
        """Blocks until the in-flight checkpoint is stored."""
        self.checkpoints.wait()

    def save_training_state(self, model, optimizer=None, step: int = 0, metrics: dict = None, epoch: int = None,
                            extra: dict = None, wait: bool = False) -> str:
        """Checkpoints model.safetensors, optimizer.pt and rng_state.pt (plus extra {name: bytes}) for step."""
        return self.save_checkpoint(train_state.training_files(model, optimizer, extra), step=step, metrics=metrics,
                                    epoch=epoch, wait=wait)

    def restore_training_state(self, model, optimizer=None):
        """Loads the checkpoint to continue from into model, optimizer and the RNGs. Returns the Resume, or None."""
        resume = self.resume_state()
        if resume is not None:
            train_state.restore_files(resume.files, model, optimizer)
        return resume

    # -- run outputs ---------------------------------------------------------------------------------------------

    def _put_json(self, name: str, body: dict):
        self.storage.put_bytes(self.ctx.output_prefix + name, json.dumps(body, sort_keys=True).encode("utf-8"))

    def record_inputs(self, dataset_version: str, files):
        """Writes inputs/manifest.json: the dataset version and its file hashes.

        files: an Artifact, or a list of {"path", "size", "sha256"} dicts.
        """
        listed = files.files if hasattr(files, "files") else files
        entries = [f.model_dump() if hasattr(f, "model_dump") else dict(f) for f in listed]
        self._put_json("inputs/manifest.json", {"datasetVersion": dataset_version, "files": entries, "attempt": self.ctx.attempt,
                                                "createdAt": _now()})

    def save_model(self, files: dict) -> str:
        """Writes the final packaged model under model/ with a MANIFEST.json. Returns the URI."""
        self.checkpoints.wait()
        uri = self.ctx.output_prefix + "model/"
        write_with_manifest(self.storage, uri, snapshot_files(files), {"attempt": self.ctx.attempt})
        return uri

    def log(self, message: str):
        """Appends a line to this attempt's log. close() uploads it to logs/attempt-N.log."""
        path = self._log_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{_now()} {message.rstrip()}\n")

    def _log_path(self) -> str:
        return os.path.join(self.ctx.workdir, "logs", f"attempt-{self.ctx.attempt}.log")

    def resume_state(self):
        """The checkpoint to continue from: the one ICIP named (ESSEDUM_RESUME_FROM) if it is valid, else the newest valid one."""
        if self.ctx.resume_from:
            manifest = self.checkpoints.read_manifest(self.ctx.resume_from)
            if manifest is not None:
                uri = self.ctx.resume_from if self.ctx.resume_from.endswith("/") else self.ctx.resume_from + "/"
                self.checkpoints.last_uri = uri
                return Resume(uri, int(manifest["step"]), self.checkpoints.load(uri))
        found = self.checkpoints.latest()
        if found is None:
            return None
        uri, manifest = found
        self.checkpoints.last_uri = uri
        return Resume(uri, int(manifest["step"]), self.checkpoints.load(uri))

    def report_evaluation(self, metrics: dict, passed: bool):
        """Posts the evaluation result. ICIP's promotion gate reads payload.passed. A failed gate ends the run with exit 43."""
        self.checkpoints.wait()  # the checkpoint being evaluated is stored before the verdict is reported
        self.metrics.flush()
        self._put_json("eval/report.json", {"passed": bool(passed), "metrics": metrics, "attempt": self.ctx.attempt,
                                            "createdAt": _now()})
        self.events.post("EVALUATION", {"passed": bool(passed), "metrics": metrics})
        if self.checkpoints.last_uri:
            self.events.lineage("EVALUATION", f"{self.ctx.run_id}:{self.ctx.attempt}:evaluation",
                                "CHECKPOINT", self.checkpoints.last_uri, "EVALUATED")
        if not passed:
            raise EvaluationGateFailed(f"evaluation gate failed: {metrics}")

    def close(self):
        """Waits for the last checkpoint, then flushes metrics, uploads the attempt log and replays spooled events.

        A failed checkpoint upload is raised after the rest has run, and only once.
        """
        error = None
        try:
            self.checkpoints.wait()
        except Exception as exc:
            error = exc
        self.metrics.flush()
        log_path = self._log_path()
        if os.path.exists(log_path):
            with open(log_path, "rb") as f:
                self.storage.put_bytes(f"{self.ctx.output_prefix}logs/attempt-{self.ctx.attempt}.log", f.read())
        self.events.flush_spool()
        if error is not None:
            raise error


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

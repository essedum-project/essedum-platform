"""Tests for the durability pieces: background checkpoint upload, training state helpers, step resume, run layout.

    cd essedum-train && python -m unittest discover -s tests -v
"""
import dataclasses
import json
import os
import random
import sys
import tempfile
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pydantic import BaseModel  # noqa: E402

from essedum_train.artifact import Artifact, current_step_dir  # noqa: E402
from essedum_train.checkpoint import CheckpointError  # noqa: E402
from essedum_train.errors import PermanentError  # noqa: E402
from essedum_train.run import EXIT_RETRYABLE, run  # noqa: E402
from essedum_train.session import Session  # noqa: E402
from essedum_train.storage import LocalStorage  # noqa: E402
from essedum_train.workflow import Workflow, step  # noqa: E402
from test_workflow import OUTPUT, Sink, make_ctx, step_events, write  # noqa: E402

try:
    import torch
    import safetensors  # noqa: F401
except ImportError:
    torch = None


class GatedStorage(LocalStorage):
    """Blocks MANIFEST.json writes of checkpoints until released, and can fail them."""

    def __init__(self, root):
        super().__init__(root)
        self.gate = threading.Event()
        self.gate.set()
        self.fail = False

    def put_bytes(self, uri, data):
        if "/ckpt/" in uri and uri.endswith("/MANIFEST.json"):
            self.gate.wait(5)
            if self.fail:
                raise OSError("object store down")
        super().put_bytes(uri, data)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.storage = GatedStorage(os.path.join(self.tmp.name, "store"))

    def tearDown(self):
        self.storage.gate.set()
        self.tmp.cleanup()

    def session(self, attempt=1, resume_from="", params=None, workdir="work"):
        ctx = dataclasses.replace(make_ctx(os.path.join(self.tmp.name, workdir), OUTPUT, params or {}),
                                  attempt=attempt, resume_from=resume_from)
        sink = Sink()
        return Session(ctx, self.storage, send=sink, sleep=lambda s: None), sink


class BackgroundCheckpointTests(Base):
    def test_save_returns_before_the_upload_finishes_and_is_invalid_until_the_manifest(self):
        s, sink = self.session()
        self.storage.gate.clear()
        uri = s.save_checkpoint({"m": b"one"}, step=1000)
        self.assertEqual(uri, OUTPUT + "ckpt/000001000/")
        self.assertIsNone(s.checkpoints.latest())          # no manifest yet: not a valid checkpoint
        self.assertEqual(sink.payloads("CHECKPOINT_SAVED"), [])
        self.storage.gate.set()
        s.wait_for_checkpoint()
        self.assertEqual(s.checkpoints.latest()[1]["step"], 1000)
        self.assertEqual([p["step"] for p in sink.payloads("CHECKPOINT_SAVED")], [1000])

    def test_next_save_blocks_while_one_is_in_flight(self):
        s, _ = self.session()
        self.storage.gate.clear()
        s.save_checkpoint({"m": b"one"}, step=1000)
        second = threading.Thread(target=lambda: s.save_checkpoint({"m": b"two"}, step=2000))
        second.start()
        second.join(0.3)
        self.assertTrue(second.is_alive(), "the second save must wait for the first")
        self.storage.gate.set()
        second.join(5)
        self.assertFalse(second.is_alive())
        s.close()
        self.assertEqual(s.checkpoints.latest()[1]["step"], 2000)

    def test_failed_upload_is_raised_once_and_close_is_repeatable(self):
        s, _ = self.session()
        self.storage.fail = True
        s.save_checkpoint({"m": b"one"}, step=1000)
        with self.assertRaises(CheckpointError):
            s.close()
        s.close()  # the error was already delivered

    def test_failed_upload_makes_the_run_retryable(self):
        s, _ = self.session()
        self.storage.fail = True

        def train(session):
            session.save_checkpoint({"m": b"one"}, step=1000)

        self.assertEqual(run(train, ctx=s.ctx, storage=self.storage, send=Sink(), sleep=lambda x: None), EXIT_RETRYABLE)

    def test_wait_true_is_synchronous(self):
        s, _ = self.session()
        s.save_checkpoint({"m": b"one"}, step=1000, wait=True)
        self.assertEqual(s.checkpoints.latest()[1]["step"], 1000)


@unittest.skipIf(torch is None, "torch and safetensors are not installed")
class TrainingStateTests(Base):
    def make(self):
        model = torch.nn.Linear(3, 2)
        opt = torch.optim.SGD(model.parameters(), lr=0.1, momentum=0.9)
        model(torch.ones(1, 3)).sum().backward()
        opt.step()
        return model, opt

    def test_model_optimizer_and_rng_round_trip_with_fixed_file_names(self):
        model, opt = self.make()
        s, _ = self.session()
        s.save_training_state(model, opt, step=500, wait=True)
        files = s.checkpoints.latest()[1]["files"]
        self.assertEqual([f["name"] for f in files], ["model.safetensors", "optimizer.pt", "rng_state.pt"])
        want_w = model.weight.detach().clone()
        want_mom = opt.state_dict()["state"][0]["momentum_buffer"].clone()
        want_draws = (random.random(), torch.rand(1).item())

        # a fresh process: new model, new optimizer, different RNG position
        model2, opt2 = self.make()
        with torch.no_grad():
            model2.weight.zero_()
        random.random(), torch.rand(5)
        s2, _ = self.session(attempt=2)
        resume = s2.restore_training_state(model2, opt2)
        self.assertEqual(resume.step, 500)
        self.assertTrue(torch.equal(model2.weight, want_w))
        self.assertTrue(torch.equal(opt2.state_dict()["state"][0]["momentum_buffer"], want_mom))
        self.assertEqual((random.random(), torch.rand(1).item()), want_draws)

    def test_restore_without_a_checkpoint_returns_none(self):
        model, opt = self.make()
        s, _ = self.session()
        self.assertIsNone(s.restore_training_state(model, opt))


class StepResumeTests(Base):
    def build(self, calls, fail_train):
        @step(cache=False)
        def prepare(max_len: int) -> dict:
            calls.append("prepare")
            return {"rows": max_len}

        @step(checkpointing=True)
        def train(prep: dict) -> dict:
            calls.append("train")
            if fail_train:
                raise RuntimeError("node lost")
            return {"loss": 0.1, "rows": prep["rows"]}

        return Workflow([prepare, train])

    def run_attempt(self, attempt, fail_train, params, workdir):
        calls = []
        s, sink = self.session(attempt=attempt, params=params, workdir=workdir)
        try:
            self.build(calls, fail_train)(s)
        finally:
            s.close()
        return calls, sink

    def test_retry_skips_completed_steps_even_without_a_cache(self):
        with self.assertRaises(RuntimeError):
            self.run_attempt(1, True, {"max_len": 4}, "w1")
        calls, sink = self.run_attempt(2, False, {"max_len": 4}, "w2")
        self.assertEqual(calls, ["train"])                       # prepare came from its recorded output
        status = {p["stepName"]: p["detail"] for p in step_events(sink) if p["detail"] in ("RESUMED", "SUCCEEDED")}
        self.assertEqual(status, {"prepare": "RESUMED", "train": "SUCCEEDED"})

    def test_first_attempt_never_skips(self):
        self.run_attempt(1, False, {"max_len": 4}, "w1")
        calls, _ = self.run_attempt(1, False, {"max_len": 4}, "w2")
        self.assertEqual(calls, ["prepare", "train"])

    def test_changed_inputs_invalidate_the_record(self):
        self.run_attempt(1, False, {"max_len": 4}, "w1")
        calls, _ = self.run_attempt(2, False, {"max_len": 5}, "w2")
        self.assertEqual(calls, ["prepare", "train"])

    def test_output_without_a_manifest_is_not_a_completed_step(self):
        self.run_attempt(1, False, {"max_len": 4}, "w1")
        os.remove(self.storage._path(OUTPUT + "steps/prepare/output/MANIFEST.json"))
        calls, _ = self.run_attempt(2, False, {"max_len": 4}, "w2")
        self.assertEqual(calls, ["prepare"])  # prepare reruns; train finished with the same inputs, so it is skipped

    def test_corrupted_output_is_not_trusted(self):
        self.run_attempt(1, False, {"max_len": 4}, "w1")
        self.storage.put_bytes(OUTPUT + "steps/prepare/output/OUTPUT.json", b'{"rows": 999}')
        calls, _ = self.run_attempt(2, False, {"max_len": 4}, "w2")
        self.assertEqual(calls, ["prepare"])  # prepare reruns; train finished with the same inputs, so it is skipped


class RunLayoutTests(Base):
    def test_cache_entry_is_a_manifest_that_points_at_the_step_output(self):
        class Out(BaseModel):
            data: Artifact

        @step(cache=True)
        def prepare(max_len: int) -> Out:
            write(os.path.join(current_step_dir(), "d"), "x.txt", "a" * max_len)
            return Out(data=Artifact.from_dir("d"))

        s, _ = self.session(params={"max_len": 3})
        Workflow([prepare])(s)
        s.close()
        base = "s3://essedum-training/cache/42/"
        keys = self.storage.list_children(base)
        self.assertEqual(len(keys), 1)
        self.assertEqual(self.storage.list_children(base + keys[0] + "/"), ["MANIFEST.json"])
        pointer = json.loads(self.storage.get_bytes(base + keys[0] + "/MANIFEST.json"))
        self.assertEqual(pointer["outputUri"], OUTPUT + "steps/prepare/output/")
        self.assertTrue(self.storage.exists(pointer["outputUri"] + "OUTPUT.json"))

    def test_inputs_eval_model_and_log_land_under_the_run(self):
        s, _ = self.session()
        s.record_inputs("ds-v3", [{"path": "a.csv", "size": 3, "sha256": "ab" * 32}])
        s.save_model({"model.safetensors": b"final"})
        s.log("starting")
        with self.assertRaises(Exception):
            s.report_evaluation({"accuracy": 0.2}, passed=False)
        s.close()
        inputs = json.loads(self.storage.get_bytes(OUTPUT + "inputs/manifest.json"))
        self.assertEqual(inputs["datasetVersion"], "ds-v3")
        self.assertEqual(inputs["files"][0]["path"], "a.csv")
        self.assertEqual(json.loads(self.storage.get_bytes(OUTPUT + "eval/report.json"))["passed"], False)
        self.assertTrue(self.storage.exists(OUTPUT + "model/MANIFEST.json"))
        self.assertIn("starting", self.storage.get_bytes(OUTPUT + "logs/attempt-1.log").decode())


class IcipContractTests(Base):
    """Event shapes that ICIP's RunEventIngestor accepts."""
    STEP_STATES = {"PENDING", "RUNNING", "SUCCEEDED", "FAILED", "SKIPPED"}
    KINDS = {"DATASET", "CODE", "IMAGE", "CONFIG", "RUN", "CHECKPOINT", "EVALUATION", "MODEL"}
    RELATIONS = {"USED", "PRODUCED", "DERIVED_FROM", "EVALUATED"}

    def edges(self, sink):
        return [(p["from"]["kind"], p["from"]["ref"], p["relation"], p["to"]["kind"], p["to"]["ref"])
                for p in sink.payloads("LINEAGE")]

    def test_step_events_use_icip_types_and_states(self):
        calls = []

        @step(cache=True)
        def prepare(max_len: int) -> dict:
            calls.append(1)
            return {"n": max_len}

        s, sink = self.session(params={"max_len": 2})
        Workflow([prepare])(s)
        s2, sink2 = self.session(params={"max_len": 2}, workdir="w2")  # second run hits the cache
        Workflow([prepare])(s2)
        kinds = {b["type"] for b in sink.bodies + sink2.bodies}
        self.assertNotIn("STEP", kinds)
        self.assertEqual([b["type"] for b in sink.bodies if b["type"].startswith("STEP")], ["STEP_STARTED", "STEP_FINISHED"])
        for p in step_events(sink) + step_events(sink2):
            self.assertIn("stepName", p)
            self.assertTrue("status" not in p or p["status"] in self.STEP_STATES)
        hit = step_events(sink2)[-1]
        self.assertEqual((hit["status"], hit["cacheHit"]), ("SKIPPED", True))
        self.assertEqual(calls, [1])

    def test_checkpoint_and_evaluation_lineage(self):
        s, sink = self.session()
        uri = s.save_checkpoint({"m": b"one"}, step=1000, wait=True)
        with self.assertRaises(Exception):
            s.report_evaluation({"accuracy": 0.2}, passed=False)
        edges = self.edges(sink)
        self.assertIn(("RUN", s.ctx.run_id, "PRODUCED", "CHECKPOINT", uri), edges)
        self.assertIn(("EVALUATION", f"{s.ctx.run_id}:1:evaluation", "EVALUATED", "CHECKPOINT", uri), edges)
        for k1, _, rel, k2, _ in edges:
            self.assertTrue({k1, k2} <= self.KINDS and rel in self.RELATIONS)

    def test_evaluation_after_resume_points_at_the_resumed_checkpoint(self):
        s, _ = self.session()
        uri = s.save_checkpoint({"m": b"one"}, step=1000, wait=True)
        s2, sink2 = self.session(attempt=2, resume_from=uri)
        s2.resume_state()
        s2.report_evaluation({"accuracy": 0.9}, passed=True)
        self.assertIn(("EVALUATION", f"{s2.ctx.run_id}:2:evaluation", "EVALUATED", "CHECKPOINT", uri), self.edges(sink2))

    def test_cache_hit_derives_from_the_producer_run(self):
        @step(cache=True)
        def prepare(max_len: int) -> dict:
            return {"n": max_len}

        s, _ = self.session(params={"max_len": 2})
        Workflow([prepare])(s)
        ctx2 = dataclasses.replace(make_ctx(os.path.join(self.tmp.name, "w2"), OUTPUT, {"max_len": 2}), run_id="other-run")
        sink2 = Sink()
        s2 = Session(ctx2, self.storage, send=sink2, sleep=lambda x: None)
        Workflow([prepare])(s2)
        self.assertIn(("RUN", "other-run", "DERIVED_FROM", "RUN", s.ctx.run_id), self.edges(sink2))
        s3, sink3 = self.session(attempt=2, params={"max_len": 2}, workdir="w3")  # same run: no self edge
        Workflow([prepare])(s3)
        self.assertEqual([e for e in self.edges(sink3) if e[2] == "DERIVED_FROM"], [])


if __name__ == "__main__":
    unittest.main()

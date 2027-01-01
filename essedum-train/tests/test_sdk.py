"""Tests for essedum-train. Standard library only, so they run without pytest:

    cd essedum-train && python -m unittest discover -s tests -v
"""
import errno
import importlib.util
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from essedum_train.checkpoint import Checkpointer, CheckpointError  # noqa: E402
from essedum_train.context import Context, ContextError  # noqa: E402
from essedum_train.errors import EvaluationGateFailed, PermanentError  # noqa: E402
from essedum_train.events import EventClient  # noqa: E402
from essedum_train.metrics import MetricLogger  # noqa: E402
from essedum_train.run import (  # noqa: E402
    EXIT_GATE_FAILED, EXIT_OK, EXIT_PERMANENT, EXIT_RETRYABLE, EXIT_STORAGE_FULL, load_callable, run)
from essedum_train.session import Session  # noqa: E402
from essedum_train.storage import LocalStorage  # noqa: E402

RUN = "8f6c1a2b-1111-4222-8333-444455556666"
TOKEN = "t" * 43
OUTPUT = f"s3://essedum-training/42/{RUN}/"


class Recorder:
    """Fake transport. Each reply is an int status or an exception instance; the last reply repeats."""

    def __init__(self, *replies):
        self.replies = list(replies) or [200]
        self.calls = []

    def __call__(self, url, body, headers):
        self.calls.append((url, body, headers))
        reply = self.replies[0] if len(self.replies) == 1 else self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply

    def events(self, event_type=None):
        return [b for _, b, _ in self.calls if event_type is None or b["type"] == event_type]


def make_ctx(workdir, resume_from=""):
    return Context(run_id=RUN, attempt=1, project="42", bucket="essedum-training", output_uri=OUTPUT,
                   resume_from=resume_from, callback_url="http://icip/events", callback_token=TOKEN, workdir=workdir)


class EventTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = make_ctx(self.tmp.name)
        self.sleeps = []

    def tearDown(self):
        self.tmp.cleanup()

    def client(self, send):
        return EventClient(self.ctx, send=send, sleep=self.sleeps.append)

    def test_envelope_and_token_header(self):
        rec = Recorder(200)
        self.assertTrue(self.client(rec).post("METRIC", {"points": []}))
        url, body, headers = rec.calls[0]
        self.assertEqual(url, "http://icip/events")
        self.assertEqual(headers, {"X-Run-Token": TOKEN})
        self.assertEqual(body["type"], "METRIC")
        self.assertEqual(body["runId"], RUN)
        self.assertEqual(body["attempt"], 1)
        self.assertTrue(body["ts"].endswith("Z"))
        self.assertTrue(body["idempotencyKey"])

    def test_retries_5xx_then_succeeds(self):
        rec = Recorder(503, 502, 200)
        self.assertTrue(self.client(rec).post("METRIC", {}))
        self.assertEqual(len(rec.calls), 3)
        self.assertEqual(self.sleeps, [1.0, 2.0])

    def test_4xx_is_not_retried_and_not_spooled(self):
        rec = Recorder(401)
        self.assertFalse(self.client(rec).post("METRIC", {}))
        self.assertEqual(len(rec.calls), 1)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, ".essedum", "events.jsonl")))

    def test_unreachable_icip_spools_then_flushes_in_order(self):
        down = Recorder(OSError("connection refused"))
        client = EventClient(self.ctx, send=down, sleep=self.sleeps.append, max_attempts=2)
        self.assertFalse(client.post("CHECKPOINT_SAVED", {"step": 1}, key="k1"))
        self.assertFalse(client.post("METRIC", {"points": []}, key="k2"))
        spool = os.path.join(self.tmp.name, ".essedum", "events.jsonl")
        with open(spool, encoding="utf-8") as f:
            self.assertEqual([json.loads(line)["idempotencyKey"] for line in f], ["k1", "k2"])

        up = Recorder(200)
        client = EventClient(self.ctx, send=up, sleep=self.sleeps.append)
        self.assertEqual(client.flush_spool(), 0)
        self.assertEqual([b["idempotencyKey"] for b in up.events()], ["k1", "k2"])
        self.assertEqual(os.path.getsize(spool), 0)


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = make_ctx(self.tmp.name)
        self.storage = LocalStorage(os.path.join(self.tmp.name, "store"))
        self.rec = Recorder(200)
        self.events = EventClient(self.ctx, send=self.rec, sleep=lambda s: None)
        self.ck = Checkpointer(self.ctx, self.storage, self.events)

    def tearDown(self):
        self.tmp.cleanup()

    def test_save_then_load_and_event(self):
        uri = self.ck.save({"model.bin": b"weights-1", "optim.bin": b"opt-1"}, step=12000, metrics={"loss": 0.4})
        self.assertEqual(uri, OUTPUT + "ckpt/000012000/")
        self.assertEqual(self.ck.load(uri), {"model.bin": b"weights-1", "optim.bin": b"opt-1"})
        event = self.rec.events("CHECKPOINT_SAVED")[0]
        self.assertEqual(event["payload"]["uri"], uri)
        manifest_bytes = self.storage.get_bytes(uri + "MANIFEST.json")
        import hashlib
        self.assertEqual(event["payload"]["manifestSha256"], hashlib.sha256(manifest_bytes).hexdigest())
        self.assertEqual(event["idempotencyKey"], f"{RUN}:1:ckpt:12000")

    def test_latest_picks_highest_valid_step(self):
        self.ck.save({"m": b"a"}, step=1000)
        self.ck.save({"m": b"b"}, step=2000)
        uri, manifest = self.ck.latest()
        self.assertEqual(manifest["step"], 2000)
        self.assertEqual(self.ck.load(uri), {"m": b"b"})

    def test_incomplete_checkpoint_without_manifest_is_ignored(self):
        self.ck.save({"m": b"a"}, step=1000)
        self.ck.save({"m": b"b"}, step=2000)
        os.remove(os.path.join(self.tmp.name, "store", "essedum-training", "42", RUN, "ckpt", "000002000", "MANIFEST.json"))
        self.assertEqual(self.ck.latest()[1]["step"], 1000)

    def test_corrupt_file_fails_validation(self):
        self.ck.save({"m": b"a"}, step=1000)
        self.ck.save({"m": b"b"}, step=2000)
        path = os.path.join(self.tmp.name, "store", "essedum-training", "42", RUN, "ckpt", "000002000", "m")
        with open(path, "wb") as f:
            f.write(b"tampered")
        self.assertEqual(self.ck.latest()[1]["step"], 1000)
        with self.assertRaises(Exception):
            self.ck.load(OUTPUT + "ckpt/000002000/")

    def test_no_checkpoints(self):
        self.assertIsNone(self.ck.latest())


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.storage = LocalStorage(os.path.join(self.tmp.name, "store"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_resume_prefers_the_checkpoint_icip_named(self):
        ctx = make_ctx(self.tmp.name)
        s = Session(ctx, self.storage, send=Recorder(200), sleep=lambda s: None)
        first = s.save_checkpoint({"m": b"one"}, step=1000)
        s.save_checkpoint({"m": b"two"}, step=2000)
        s.wait_for_checkpoint()  # uploads run in the background

        named = Session(make_ctx(self.tmp.name, resume_from=first), self.storage, send=Recorder(200), sleep=lambda s: None)
        self.assertEqual(named.resume_state().step, 1000)
        newest = Session(make_ctx(self.tmp.name), self.storage, send=Recorder(200), sleep=lambda s: None)
        self.assertEqual(newest.resume_state().step, 2000)
        self.assertEqual(newest.resume_state().files, {"m": b"two"})

    def test_metrics_are_batched_into_one_event(self):
        rec = Recorder(200)
        client = EventClient(make_ctx(self.tmp.name), send=rec, sleep=lambda s: None)
        clock = [0.0]
        logger = MetricLogger(client, clock=lambda: clock[0], max_points=200, flush_seconds=5.0)
        logger.log("loss", 0.9, 1)
        logger.log("acc", 0.5, 1)
        logger.log("loss", 0.8, 2)
        self.assertEqual(rec.events("METRIC"), [])
        clock[0] = 6.0
        logger.log("loss", 0.7, 3)  # time-based flush
        [event] = rec.events("METRIC")
        points = event["payload"]["points"]
        self.assertEqual([p["step"] for p in points], [1, 2, 3])
        self.assertEqual(points[0]["metrics"], {"loss": 0.9, "acc": 0.5})

    def test_metric_must_be_a_number(self):
        logger = MetricLogger(EventClient(make_ctx(self.tmp.name), send=Recorder(200)))
        with self.assertRaises(TypeError):
            logger.log("loss", "high", 1)

    def test_failed_gate_raises_and_posts_evaluation(self):
        rec = Recorder(200)
        s = Session(make_ctx(self.tmp.name), self.storage, send=rec, sleep=lambda s: None)
        with self.assertRaises(EvaluationGateFailed):
            s.report_evaluation({"accuracy": 0.4}, passed=False)
        self.assertEqual(rec.events("EVALUATION")[0]["payload"], {"passed": False, "metrics": {"accuracy": 0.4}})


class FakeClientError(Exception):
    """Same shape as botocore's ClientError (a `response` dict), so these tests need no botocore."""

    def __init__(self, code, message):
        super().__init__(f"An error occurred ({code}) when calling the PutObject operation: {message}")
        self.response = {"Error": {"Code": code, "Message": message}}


class FailingStorage(LocalStorage):
    """Every upload fails with the given error, like a bucket whose volume is full."""

    def __init__(self, root, error):
        super().__init__(root)
        self.error = error

    def put_bytes(self, uri, data):
        raise self.error


MINIO_FULL = "We encountered an internal error, please try again.: cause(no space left on device)"


class RunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = make_ctx(self.tmp.name)
        self.storage = LocalStorage(os.path.join(self.tmp.name, "store"))

    def tearDown(self):
        self.tmp.cleanup()

    def go(self, train):
        return run(train, ctx=self.ctx, storage=self.storage, send=Recorder(200), sleep=lambda s: None)

    def test_exit_codes(self):
        def ok(s):
            s.log_metric("loss", 0.1, 1)

        def user_error(s):
            raise PermanentError("bad learning rate")

        def gate(s):
            s.report_evaluation({"accuracy": 0.1}, passed=False)

        def crash(s):
            raise RuntimeError("cuda out of memory")

        self.assertEqual(self.go(ok), EXIT_OK)
        self.assertEqual(self.go(user_error), EXIT_PERMANENT)
        self.assertEqual(self.go(gate), EXIT_GATE_FAILED)
        self.assertEqual(self.go(crash), EXIT_RETRYABLE)

    def go_full(self, train, error):
        storage = FailingStorage(os.path.join(self.tmp.name, "full"), error)
        return run(train, ctx=self.ctx, storage=storage, send=Recorder(200), sleep=lambda s: None)

    def test_full_storage_is_not_retried_for_a_foreground_save(self):
        def train(s):
            s.save_checkpoint({"model.bin": b"x"}, step=1, wait=True)

        error = FakeClientError("InternalError", MINIO_FULL)
        self.assertEqual(self.go_full(train, error), EXIT_STORAGE_FULL)

    def test_full_storage_is_not_retried_for_a_background_save(self):
        # save_async uploads in a thread; the error comes back wrapped as CheckpointError(...) from error.
        def waits(s):
            s.save_checkpoint({"model.bin": b"x"}, step=1)
            s.wait_for_checkpoint()

        def never_waits(s):  # the failure surfaces from close(), which run() calls after train returns
            s.save_checkpoint({"model.bin": b"x"}, step=1)

        error = FakeClientError("InternalError", MINIO_FULL)
        self.assertEqual(self.go_full(waits, error), EXIT_STORAGE_FULL)
        self.assertEqual(self.go_full(never_waits, error), EXIT_STORAGE_FULL)

    def test_full_storage_is_found_through_a_wrapped_error(self):
        def train(s):
            try:
                raise FakeClientError("InternalError", MINIO_FULL)
            except FakeClientError as inner:
                raise CheckpointError("checkpoint upload failed") from inner

        self.assertEqual(self.go(train), EXIT_STORAGE_FULL)

    def test_full_storage_error_codes_and_full_local_disk(self):
        def minio_code(s):
            raise FakeClientError("XMinioStorageFull", "Storage backend has reached its minimum free drive threshold.")

        def local_disk(s):
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

        self.assertEqual(self.go(minio_code), EXIT_STORAGE_FULL)
        self.assertEqual(self.go(local_disk), EXIT_STORAGE_FULL)

    @unittest.skipUnless(importlib.util.find_spec("botocore"), "botocore is not installed")
    def test_full_storage_with_the_real_botocore_error(self):
        from botocore.exceptions import ClientError
        error = ClientError({"Error": {"Code": "InternalError", "Message": MINIO_FULL}}, "PutObject")

        def train(s):
            s.save_checkpoint({"model.bin": b"x"}, step=1, wait=True)

        self.assertEqual(self.go_full(train, error), EXIT_STORAGE_FULL)

    def test_other_failures_stay_retryable(self):
        def other_s3_error(s):
            raise FakeClientError("InternalError", "We encountered an internal error, please try again.")

        def access_denied(s):
            raise FakeClientError("AccessDenied", "Access Denied")

        def other_os_error(s):
            raise OSError(errno.EACCES, "Permission denied")

        def plain_error_that_mentions_it(s):  # only storage errors count, not any exception with the words in it
            raise RuntimeError("no space left on device")

        def checkpoint_error_without_cause(s):
            raise CheckpointError("checkpoint upload failed")

        for train in (other_s3_error, access_denied, other_os_error, plain_error_that_mentions_it,
                      checkpoint_error_without_cause):
            self.assertEqual(self.go(train), EXIT_RETRYABLE, train.__name__)

    def test_a_cycle_in_the_error_chain_does_not_hang(self):
        def train(s):
            first, second = RuntimeError("a"), RuntimeError("b")
            first.__cause__, second.__cause__ = second, first
            raise first

        self.assertEqual(self.go(train), EXIT_RETRYABLE)

    def test_a_full_local_disk_still_gives_exit_44_when_the_attempt_log_cannot_be_written(self):
        def train(s):
            s.log = lambda message: (_ for _ in ()).throw(OSError(errno.ENOSPC, "No space left on device"))
            raise OSError(errno.ENOSPC, "No space left on device")

        self.assertEqual(self.go(train), EXIT_STORAGE_FULL)

    def test_setup_failure_is_permanent(self):
        self.assertEqual(run(lambda s: None, ctx=None, storage=self.storage, send=Recorder(200)), EXIT_PERMANENT)

    def test_context_from_env_requires_variables(self):
        with self.assertRaises(ContextError):
            Context.from_env({})
        ctx = Context.from_env({
            "ESSEDUM_RUN_ID": RUN, "ESSEDUM_ATTEMPT": "2", "ESSEDUM_PROJECT": "42",
            "ESSEDUM_STORAGE_BUCKET": "essedum-training", "ESSEDUM_OUTPUT_URI": OUTPUT,
            "ESSEDUM_CALLBACK_URL": "http://icip/events", "ESSEDUM_CALLBACK_TOKEN": TOKEN,
        })
        self.assertEqual((ctx.attempt, ctx.resume_from, ctx.workdir), (2, "", "/workspace"))

    def test_entrypoint_spec(self):
        self.assertEqual(load_callable("json:dumps").__name__, "dumps")
        with self.assertRaises(PermanentError):
            load_callable("no_colon_here")
        with self.assertRaises(PermanentError):
            load_callable("does_not_exist_mod:fn")


if __name__ == "__main__":
    unittest.main()

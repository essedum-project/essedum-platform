"""Tests for the workflow runner and cache keys. Standard library plus pydantic:

    cd essedum-train && python -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pydantic import BaseModel  # noqa: E402

from essedum_train.artifact import Artifact, current_step_dir  # noqa: E402
from essedum_train.cache import cache_key  # noqa: E402
from essedum_train.context import Context, ContextError  # noqa: E402
from essedum_train.errors import PermanentError  # noqa: E402
from essedum_train.run import EXIT_OK, EXIT_PERMANENT  # noqa: E402
from essedum_train.session import Session  # noqa: E402
from essedum_train.storage import LocalStorage  # noqa: E402
from essedum_train.workflow import Workflow, step  # noqa: E402

RUN = "8f6c1a2b-1111-4222-8333-444455556666"
TOKEN = "t" * 43
OUTPUT = f"s3://essedum-training/42/{RUN}/"
OUTPUT_2 = "s3://essedum-training/42/second-run/"


class PrepOut(BaseModel):
    train: Artifact
    val: Artifact


class TrainOut(BaseModel):
    model: Artifact


class Sink:
    """Fake ICIP transport that accepts everything and keeps the bodies."""

    def __init__(self):
        self.bodies = []

    def __call__(self, url, body, headers):
        self.bodies.append(body)
        return 200

    def payloads(self, kind):
        return [b["payload"] for b in self.bodies if b["type"] == kind]


def step_events(sink):
    """STEP_STARTED / STEP_FINISHED payloads in the order they were sent."""
    return [b["payload"] for b in sink.bodies if b["type"] in ("STEP_STARTED", "STEP_FINISHED")]


def make_ctx(workdir, output_uri, params):
    return Context(run_id=RUN, attempt=1, project="42", bucket="essedum-training", output_uri=output_uri,
                   resume_from="", callback_url="http://icip/events", callback_token=TOKEN, workdir=workdir,
                   params=params, code_commit="abc123", image_digest="sha256:img")


def write(directory, name, text):
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, name), "w") as f:
        f.write(text)


def build(calls, seen):
    @step(cache=True)
    def prepare(max_len: int) -> PrepOut:
        calls.append("prepare")
        base = current_step_dir()
        write(os.path.join(base, "train"), "data.txt", "a" * max_len)
        write(os.path.join(base, "val"), "data.txt", "b" * max_len)
        return PrepOut(train=Artifact.from_dir("train"), val=Artifact.from_dir("val"))

    @step(checkpointing=True)
    def train(data: PrepOut, learning_rate: float) -> TrainOut:
        calls.append("train")
        with open(os.path.join(data.train.path, "data.txt")) as f:
            seen.append(f.read())
        write(os.path.join(current_step_dir(), "model"), "weights.bin", str(learning_rate))
        return TrainOut(model=Artifact.from_dir("model"))

    @step
    def evaluation(data: PrepOut, trained: TrainOut) -> dict:
        calls.append("evaluation")
        return {"accuracy": 0.9, "weightBytes": sum(f.size for f in trained.model.files)}

    return Workflow([prepare, train, evaluation])


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.storage = LocalStorage(os.path.join(self.tmp.name, "store"))
        self.calls, self.seen = [], []
        self.wf = build(self.calls, self.seen)

    def tearDown(self):
        self.tmp.cleanup()

    def execute(self, params, output_uri=OUTPUT, workdir="work1", wf=None):
        ctx = make_ctx(os.path.join(self.tmp.name, workdir), output_uri, params)
        sink = Sink()
        session = Session(ctx, self.storage, send=sink, sleep=lambda s: None)
        (wf or self.wf)(session)
        session.close()
        return sink

    def test_steps_run_in_order_and_hand_artifacts_downstream(self):
        sink = self.execute({"max_len": 3, "learning_rate": 0.1})
        self.assertEqual(self.calls, ["prepare", "train", "evaluation"])
        self.assertEqual(self.seen, ["aaa"])
        statuses = [(p["stepName"], p["detail"]) for p in step_events(sink)]
        self.assertEqual(statuses, [("prepare", "STARTED"), ("prepare", "SUCCEEDED"),
                                    ("train", "STARTED"), ("train", "SUCCEEDED"),
                                    ("evaluation", "STARTED"), ("evaluation", "SUCCEEDED")])
        self.assertTrue(self.storage.exists(OUTPUT + "steps/evaluation/output/OUTPUT.json"))

    def test_cache_hit_skips_the_step_and_downloads_its_outputs(self):
        self.execute({"max_len": 3, "learning_rate": 0.1})
        self.calls.clear()
        self.seen.clear()
        sink = self.execute({"max_len": 3, "learning_rate": 0.1}, output_uri=OUTPUT_2, workdir="work2")
        # prepare and evaluation hit the cache; train has cache=False, so it runs again on the downloaded inputs.
        self.assertEqual(self.calls, ["train"])
        self.assertEqual(self.seen, ["aaa"])
        hits = {p["stepName"] for p in step_events(sink) if p["detail"] == "CACHE_HIT"}
        self.assertEqual(hits, {"prepare", "evaluation"})
        self.assertEqual(self.storage.get_bytes(OUTPUT_2 + "steps/evaluation/output/OUTPUT.json"),
                         self.storage.get_bytes(OUTPUT + "steps/evaluation/output/OUTPUT.json"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "work2", "inputs", "evaluation")))

    def test_changed_parameter_misses_the_cache(self):
        self.execute({"max_len": 3, "learning_rate": 0.1})
        self.calls.clear()
        self.execute({"max_len": 4, "learning_rate": 0.1}, output_uri=OUTPUT_2, workdir="work2")
        self.assertIn("prepare", self.calls)

    def test_bad_parameter_fails_before_any_step_runs(self):
        with self.assertRaises(PermanentError):
            self.execute({"max_len": 3, "learning_rate": "fast"})
        with self.assertRaises(PermanentError):
            self.execute({"max_len": 3})  # learning_rate is missing
        self.assertEqual(self.calls, [])

    def test_unbindable_parameter_is_rejected(self):
        @step
        def orphan(weights: TrainOut) -> dict:
            return {}

        with self.assertRaises(PermanentError):
            self.execute({"max_len": 3, "learning_rate": 0.1}, wf=Workflow([orphan]))

    def test_output_of_the_wrong_type_is_permanent(self):
        @step
        def bad() -> TrainOut:
            return "not a model"

        ctx = make_ctx(os.path.join(self.tmp.name, "work1"), OUTPUT, {})
        code = Workflow([bad]).run(exit_process=False, ctx=ctx, storage=self.storage, send=Sink(), sleep=lambda s: None)
        self.assertEqual(code, EXIT_PERMANENT)

    def test_entrypoint_exit_code_is_zero_on_success(self):
        ctx = make_ctx(os.path.join(self.tmp.name, "work1"), OUTPUT, {"max_len": 2, "learning_rate": 0.5})
        code = self.wf.run(exit_process=False, ctx=ctx, storage=self.storage, send=Sink(), sleep=lambda s: None)
        self.assertEqual(code, EXIT_OK)

    def test_checkpointing_steps_are_not_cached_by_default(self):
        @step
        def plain() -> dict:
            return {}

        @step(checkpointing=True)
        def ckpt() -> dict:
            return {}

        self.assertTrue(plain.cache)
        self.assertFalse(ckpt.cache)

    def test_step_names_must_be_unique(self):
        @step
        def same() -> dict:
            return {}

        with self.assertRaises(ValueError):
            Workflow([same, same])

    def test_artifact_path_outside_a_step_is_rejected(self):
        with self.assertRaises(PermanentError):
            Artifact.from_dir("relative")


class CacheKeyTests(unittest.TestCase):
    def artifact(self, path, text):
        d = os.path.join(path, "a")
        write(d, "f.txt", text)
        return Artifact.from_dir(d)

    def test_key_is_stable_and_ignores_local_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = self.artifact(tmp, "x")
            moved = a.model_copy(update={"path": "/somewhere/else"})
            k1 = cache_key("prep", "src", "c", "img", {"n": 1}, {"data": a})
            self.assertEqual(k1, cache_key("prep", "src", "c", "img", {"n": 1}, {"data": moved}))

    def test_key_changes_with_each_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = self.artifact(tmp, "x")
            base = cache_key("prep", "src", "c", "img", {"n": 1}, {"data": a})
            self.assertNotEqual(base, cache_key("prep", "src2", "c", "img", {"n": 1}, {"data": a}))
            self.assertNotEqual(base, cache_key("prep", "src", "c2", "img", {"n": 1}, {"data": a}))
            self.assertNotEqual(base, cache_key("prep", "src", "c", "img2", {"n": 1}, {"data": a}))
            self.assertNotEqual(base, cache_key("prep", "src", "c", "img", {"n": 2}, {"data": a}))
            other = self.artifact(os.path.join(tmp, "other"), "y")
            self.assertNotEqual(base, cache_key("prep", "src", "c", "img", {"n": 1}, {"data": other}))


class ContextParamsTests(unittest.TestCase):
    ENV = {
        "ESSEDUM_RUN_ID": RUN, "ESSEDUM_ATTEMPT": "1", "ESSEDUM_PROJECT": "42",
        "ESSEDUM_STORAGE_BUCKET": "essedum-training", "ESSEDUM_OUTPUT_URI": OUTPUT,
        "ESSEDUM_CALLBACK_URL": "http://icip/events", "ESSEDUM_CALLBACK_TOKEN": TOKEN,
    }

    def test_params_are_read_from_env(self):
        ctx = Context.from_env({**self.ENV, "ESSEDUM_PARAMS": '{"learning_rate": 0.1}',
                                "ESSEDUM_CODE_COMMIT": "abc", "ESSEDUM_IMAGE_DIGEST": "sha256:x"})
        self.assertEqual((ctx.params, ctx.code_commit, ctx.image_digest), ({"learning_rate": 0.1}, "abc", "sha256:x"))

    def test_params_must_be_a_json_object(self):
        with self.assertRaises(ContextError):
            Context.from_env({**self.ENV, "ESSEDUM_PARAMS": "[1, 2]"})
        with self.assertRaises(ContextError):
            Context.from_env({**self.ENV, "ESSEDUM_PARAMS": "{not json"})


if __name__ == "__main__":
    unittest.main()

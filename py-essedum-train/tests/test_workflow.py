"""Typed workflow: binding, validation before work, caching, resume, artifacts."""
import os

import pytest
from pydantic import BaseModel

from essedum_train import Artifact, PermanentError, Workflow, checkpoint, step
from essedum_train.errors import ValidationFailed
from essedum_train.runtime import install, uninstall
from tests.helpers import make_runtime, new_bucket


class PrepOut(BaseModel):
    train: Artifact
    val: Artifact


class TrainOut(BaseModel):
    model: Artifact
    epochs_done: int


def build_workflow(calls, crash_after_checkpoint=False, cache_prepare=True):
    @step(cache=cache_prepare)
    def prepare(dataset: Artifact, max_len: int) -> PrepOut:
        calls.append("prepare")
        assert os.path.isdir(dataset.localize())
        train = Artifact.from_dir("train")
        val = Artifact.from_dir("val")
        with open(os.path.join(train.local, "data.txt"), "w") as f:
            f.write(f"max_len={max_len}")
        with open(os.path.join(val.local, "data.txt"), "w") as f:
            f.write("val")
        return PrepOut(train=train, val=val)

    @step(checkpointing=True)
    def train(data: PrepOut, learning_rate: float, epochs: int) -> TrainOut:
        calls.append("train")
        state = checkpoint.latest()
        start = state.step if state else 0
        calls.append(f"start={start}")
        if crash_after_checkpoint and start == 0:
            checkpoint.save({"model": {"w": 1}}, step=2)
            raise RuntimeError("pod killed")
        model = Artifact.from_dir("model")
        with open(os.path.join(model.local, "weights.bin"), "wb") as f:
            f.write(b"w")
        return TrainOut(model=model, epochs_done=epochs)

    return Workflow([prepare, train])


def setup(tmp_path, bucket, **kw):
    rt = make_runtime(bucket, str(tmp_path / "ws"), **kw)
    input_dir = tmp_path / "ws" / "inputs"
    input_dir.mkdir(parents=True, exist_ok=True)
    (input_dir / "rows.csv").write_text("a,b")
    install(rt)
    return rt


PARAMS = {"max_len": 128, "learning_rate": 0.0002, "epochs": 3}


@pytest.fixture(autouse=True)
def _clean():
    yield
    uninstall()


def test_runs_steps_publishes_artifacts_and_records_output(tmp_path):
    bucket, calls = new_bucket(), []
    rt = setup(tmp_path, bucket, params=PARAMS, input_uri=f"{bucket}/inputs-src")
    outputs = build_workflow(calls).run(rt)
    assert calls == ["prepare", "train", "start=0"]
    assert outputs["train"].epochs_done == 3
    assert outputs["train"].model.uri.endswith("/steps/train/output/artifacts/model")
    assert len(outputs["train"].model.sha256) == 64
    assert rt.run.child("steps/prepare/output").exists("output.json")
    types = [e["type"] for e in rt.events.sent]
    assert types.count("STEP_STARTED") == 2 and types.count("STEP_FINISHED") == 2


def test_validation_fails_before_any_step_runs(tmp_path):
    calls = []
    rt = setup(tmp_path, new_bucket(), params={"learning_rate": 0.1, "epochs": 1}, input_uri="memory://x")
    with pytest.raises(ValidationFailed, match="max_len"):
        build_workflow(calls).run(rt)
    assert calls == []


def test_parameter_type_mismatch_fails_validation(tmp_path):
    rt = setup(tmp_path, new_bucket(), params={**PARAMS, "max_len": "not-a-number"}, input_uri="memory://x")
    with pytest.raises(ValidationFailed, match="max_len"):
        build_workflow([]).run(rt)


def test_missing_input_artifact_fails_validation(tmp_path):
    rt = setup(tmp_path, new_bucket(), params=PARAMS)  # no input_uri
    with pytest.raises(ValidationFailed, match="ESSEDUM_INPUT_URI"):
        build_workflow([]).run(rt)


def test_cache_hit_skips_step_and_reuses_outputs(tmp_path):
    bucket = new_bucket()
    calls1 = []
    rt1 = setup(tmp_path, bucket, run_id="run-one", params=PARAMS, input_uri="memory://in")
    first = build_workflow(calls1).run(rt1)

    calls2 = []
    rt2 = setup(tmp_path, bucket, run_id="run-two", params=PARAMS, input_uri="memory://in")
    second = build_workflow(calls2).run(rt2)

    assert "prepare" not in calls2 and "train" in calls2
    hit = [e for e in rt2.events.of("STEP_FINISHED") if e["payload"].get("cacheHit")]
    assert hit and hit[0]["payload"]["step"] == "prepare"
    assert second["prepare"].train.uri == first["prepare"].train.uri
    assert any(e["payload"]["edges"][0]["relation"] == "DERIVED_FROM" for e in rt2.events.of("LINEAGE"))


def test_changed_param_misses_cache(tmp_path):
    bucket = new_bucket()
    calls1, calls2 = [], []
    build_workflow(calls1).run(setup(tmp_path, bucket, run_id="a", params=PARAMS, input_uri="memory://in"))
    build_workflow(calls2).run(setup(tmp_path, bucket, run_id="b", params={**PARAMS, "max_len": 256},
                                     input_uri="memory://in"))
    assert "prepare" in calls2


def test_resume_skips_completed_steps_and_restores_checkpoint(tmp_path):
    bucket = new_bucket()
    calls1 = []
    rt1 = setup(tmp_path, bucket, run_id="r1", attempt=1, params=PARAMS, input_uri="memory://in")
    with pytest.raises(RuntimeError):
        build_workflow(calls1, crash_after_checkpoint=True, cache_prepare=False).run(rt1)
    rt1.checkpoint.wait()
    ckpt = rt1.checkpoint.latest()
    assert ckpt is not None and ckpt.step == 2

    calls2 = []
    rt2 = setup(tmp_path, bucket, run_id="r1", attempt=2, params=PARAMS, input_uri="memory://in",
                resume_from=ckpt.uri)
    outputs = build_workflow(calls2, cache_prepare=False).run(rt2)
    assert "prepare" not in calls2                  # restored from its recorded output
    assert "start=2" in calls2                      # training resumed from the checkpoint step
    assert outputs["train"].epochs_done == 3
    skipped = [e for e in rt2.events.of("STEP_FINISHED") if e["payload"].get("skipped")]
    assert skipped and skipped[0]["payload"]["step"] == "prepare"


def test_step_returning_wrong_type_is_permanent(tmp_path):
    @step
    def bad(max_len: int) -> PrepOut:
        return {"nope": 1}  # not a valid PrepOut
    rt = setup(tmp_path, new_bucket(), params={"max_len": 1}, input_uri="memory://in")
    with pytest.raises(PermanentError, match="invalid PrepOut"):
        Workflow([bad]).run(rt)


def test_steps_need_unique_names_and_decorator():
    @step
    def same(): return 1
    with pytest.raises(ValueError):
        Workflow([same, same])
    with pytest.raises(ValueError):
        Workflow([lambda: 1])


def test_artifact_localize_verifies_and_downloads(tmp_path):
    from essedum_train.artifact import publish
    from essedum_train.storage import Store
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text("hello")
    art = Artifact(local=str(src))
    dest = Store.open(new_bucket() + "/art")
    publish(art, dest)
    setup(tmp_path, new_bucket(), params={})
    local = Artifact(uri=art.uri, sha256=art.sha256).localize()
    assert open(os.path.join(local, "a.txt")).read() == "hello"


def test_artifact_localize_rejects_wrong_hash(tmp_path):
    from essedum_train.artifact import publish
    from essedum_train.errors import EssedumError
    from essedum_train.storage import Store
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text("hello")
    art = Artifact(local=str(src))
    publish(art, Store.open(new_bucket() + "/art2"))
    setup(tmp_path, new_bucket(), params={})
    with pytest.raises(EssedumError):
        Artifact(uri=art.uri, sha256="0" * 64).localize()

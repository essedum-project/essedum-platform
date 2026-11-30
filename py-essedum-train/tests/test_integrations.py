"""Hugging Face callback, driven with the same arguments the Trainer passes."""
import os
import types

import pytest

from essedum_train import checkpoint
from essedum_train.integrations import EssedumCallback
from essedum_train.runtime import install, uninstall
from tests.helpers import make_runtime, new_bucket


@pytest.fixture
def rt(tmp_path):
    runtime = make_runtime(new_bucket(), str(tmp_path / "ws"))
    install(runtime)
    yield runtime
    uninstall()


def test_on_log_forwards_numeric_values_only(rt):
    cb = EssedumCallback()
    state = types.SimpleNamespace(global_step=10, log_history=[])
    cb.on_log(None, state, None, logs={"loss": 0.5, "epoch": 1, "name": "x", "flag": True})
    rt.metrics.flush()
    names = [p["name"] for p in rt.events.of("METRICS")[0]["payload"]["points"]]
    assert names == ["loss", "epoch"]


def test_on_save_uploads_trainer_checkpoint_dir(rt, tmp_path):
    out = tmp_path / "hf-out"
    ckpt = out / "checkpoint-300"
    ckpt.mkdir(parents=True)
    (ckpt / "model.safetensors").write_bytes(b"w")
    state = types.SimpleNamespace(global_step=300, log_history=[{"loss": 0.9}])
    EssedumCallback().on_save(types.SimpleNamespace(output_dir=str(out)), state, None)
    rt.checkpoint.wait()
    info = checkpoint.latest()
    assert info.step == 300 and info.metrics == {"loss": 0.9}


def test_resume_dir_returns_none_without_checkpoints(rt, tmp_path):
    assert EssedumCallback.resume_dir(str(tmp_path / "resume")) is None


def test_resume_dir_downloads_latest(rt, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "model.bin").write_bytes(b"abc")
    checkpoint.save_directory(str(src), step=50)
    rt.checkpoint.wait()
    dest = str(tmp_path / "resume")
    assert EssedumCallback.resume_dir(dest) == dest
    assert os.path.exists(os.path.join(dest, "model.bin"))

"""Checkpoints: atomic manifests, background upload, resume and integrity."""
import os
import random

import pytest

from essedum_train import checkpoint
from essedum_train.errors import CheckpointError
from essedum_train.runtime import install, uninstall
from tests.helpers import make_runtime, new_bucket


@pytest.fixture
def rt(tmp_path):
    runtime = make_runtime(new_bucket(), str(tmp_path / "ws"))
    install(runtime)
    yield runtime
    uninstall()


def test_save_then_latest_and_load(rt):
    rt.checkpoint.save({"model": {"w": [1, 2]}, "optim": {"lr": 0.1}}, step=12000,
                       metrics={"loss": 0.412})
    rt.checkpoint.wait()
    info = checkpoint.latest()
    assert info.step == 12000 and info.metrics == {"loss": 0.412}
    assert info.uri.endswith("/ckpt/000012000/")
    state = checkpoint.load(info.uri)
    assert state == {"model": {"w": [1, 2]}, "optim": {"lr": 0.1}}


def test_latest_prefers_newest_valid_checkpoint(rt):
    checkpoint.save({"m": 1}, step=1000)
    checkpoint.save({"m": 2}, step=2000)
    rt.checkpoint.wait()
    assert checkpoint.latest().step == 2000


def test_checkpoint_without_manifest_is_ignored(rt):
    checkpoint.save({"m": 1}, step=1000)
    rt.checkpoint.wait()
    rt.run.child("ckpt/000002000").put_bytes(b"partial", "m.pt")  # crashed before MANIFEST
    assert checkpoint.latest().step == 1000


def test_truncated_file_makes_checkpoint_invalid(rt):
    checkpoint.save({"m": list(range(50))}, step=1000)
    rt.checkpoint.wait()
    rt.run.child("ckpt/000001000").put_bytes(b"x", "m.pt")  # size no longer matches manifest
    assert checkpoint.latest() is None


def test_checksum_mismatch_is_refused_on_load(rt):
    checkpoint.save({"m": 1}, step=1000)
    rt.checkpoint.wait()
    info = checkpoint.latest()
    same_size = rt.run.child("ckpt/000001000").get_bytes("m.pt")
    rt.run.child("ckpt/000001000").put_bytes(bytes(b ^ 0xFF for b in same_size), "m.pt")
    with pytest.raises(CheckpointError):
        checkpoint.load(info.uri)


def test_rng_state_restored_on_load(rt):
    random.seed(7)
    checkpoint.save({"m": 1}, step=500)           # snapshot RNG here
    rt.checkpoint.wait()
    expected = random.random()
    random.random()                                # advance the generator
    checkpoint.load(checkpoint.latest().uri)
    assert random.random() == expected


def test_checkpoint_posts_event_and_lineage(rt):
    checkpoint.save({"m": 1}, step=12000, metrics={"loss": 0.4})
    rt.checkpoint.wait()
    (ev,) = rt.events.of("CHECKPOINT_SAVED")
    assert ev["key"] == f"{rt.ctx.run_id}:{rt.ctx.attempt}:ckpt:12000"
    assert ev["payload"]["step"] == 12000 and len(ev["payload"]["manifestSha256"]) == 64
    (lin,) = rt.events.of("LINEAGE")
    assert lin["payload"]["edges"][0]["relation"] == "PRODUCED"


def test_reserved_name_rejected(rt):
    with pytest.raises(CheckpointError):
        checkpoint.save({"rng_state": 1}, step=1)


def test_second_save_waits_for_first_and_surfaces_upload_errors(rt, monkeypatch):
    def broken(*args, **kwargs):
        raise OSError("bucket unavailable")
    monkeypatch.setattr(rt.checkpoint, "_upload", broken)
    checkpoint.save({"m": 1}, step=1)
    with pytest.raises(OSError):
        checkpoint.save({"m": 2}, step=2)  # previous upload's error is re-raised here


def test_save_directory_and_download_latest(rt, tmp_path):
    src = tmp_path / "hf-ckpt"
    (src / "sub").mkdir(parents=True)
    (src / "model.safetensors").write_bytes(b"weights")
    (src / "sub" / "trainer_state.json").write_bytes(b"{}")
    checkpoint.save_directory(str(src), step=300, metrics={"loss": 1.0})
    rt.checkpoint.wait()
    dest = str(tmp_path / "resume")
    info = checkpoint.download_latest(dest)
    assert info.step == 300
    assert open(os.path.join(dest, "model.safetensors"), "rb").read() == b"weights"
    assert os.path.exists(os.path.join(dest, "sub", "trainer_state.json"))


def test_download_latest_none_when_empty(rt, tmp_path):
    assert checkpoint.download_latest(str(tmp_path / "x")) is None

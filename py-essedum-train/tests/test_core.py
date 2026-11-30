"""Context, storage, manifests, events, metrics, cache and lineage."""
import types

import pytest
import requests

from essedum_train import manifest as mf
from essedum_train.cache import cache_key, StepCache
from essedum_train.context import RunContext
from essedum_train.errors import PermanentError
from essedum_train.events import EventSink
from essedum_train.metrics import MetricBuffer
from essedum_train.storage import Store
from tests.helpers import FakeEvents, new_bucket


# ---- context ---------------------------------------------------------------

def env(**over):
    base = {"ESSEDUM_STORAGE_BUCKET": "essedum-training", "ESSEDUM_ATTEMPT": "2",
            "ESSEDUM_RUN_ID": "8f6c", "ESSEDUM_PROJECT_ID": "42"}
    base.update(over)
    return base


def test_context_reads_executor_env():
    ctx = RunContext.from_env(env(ESSEDUM_PARAMS='{"lr": 0.1}', ESSEDUM_EVAL_GATES='[{"metric":"f1","min":0.5}]',
                                  ESSEDUM_CALLBACK_URL="http://icip/x", ESSEDUM_RESUME_FROM="s3://b/ck/"))
    assert ctx.bucket == "s3://essedum-training"
    assert ctx.run_root == "s3://essedum-training/42/8f6c"
    assert ctx.cache_root == "s3://essedum-training/cache/42"
    assert ctx.attempt == 2 and ctx.params == {"lr": 0.1}
    assert ctx.eval_gates == [{"metric": "f1", "min": 0.5}]
    assert ctx.resume_from == "s3://b/ck/"


@pytest.mark.parametrize("missing", ["ESSEDUM_RUN_ID", "ESSEDUM_PROJECT_ID", "ESSEDUM_STORAGE_BUCKET"])
def test_context_requires_identity(missing):
    e = env()
    del e[missing]
    with pytest.raises(PermanentError):
        RunContext.from_env(e)


def test_context_rejects_bad_json_and_attempt():
    with pytest.raises(PermanentError):
        RunContext.from_env(env(ESSEDUM_PARAMS="{nope"))
    with pytest.raises(PermanentError):
        RunContext.from_env(env(ESSEDUM_PARAMS="[1,2]"))
    with pytest.raises(PermanentError):
        RunContext.from_env(env(ESSEDUM_ATTEMPT="x"))


# ---- storage and manifests -------------------------------------------------

def test_store_roundtrip_and_listing():
    s = Store.open(new_bucket() + "/run")
    s.put_bytes(b"hello", "a/b.txt")
    assert s.get_bytes("a/b.txt") == b"hello"
    assert s.exists("a/b.txt") and not s.exists("a/missing")
    assert s.child("a").ls_names() == ["b.txt"]
    with pytest.raises(FileNotFoundError):
        s.get_bytes("nope")


def test_manifest_hashes_files_and_skips_itself(tmp_path):
    (tmp_path / "x.bin").write_bytes(b"abc")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "y.bin").write_bytes(b"defg")
    m = mf.build(str(tmp_path), {"kind": "test"})
    assert [f["path"] for f in m["files"]] == ["sub/y.bin", "x.bin"]
    assert m["files"][1]["sha256"] == mf.sha256_bytes(b"abc")
    assert m["files"][1]["size"] == 3
    (tmp_path / mf.MANIFEST).write_bytes(b"{}")
    assert mf.build(str(tmp_path), {})["files"] == m["files"]  # manifest never lists itself


def test_download_tree_copies_everything(tmp_path):
    s = Store.open(new_bucket() + "/t")
    s.put_bytes(b"1", "d/one.txt")
    s.put_bytes(b"2", "d/two/three.txt")
    names = s.child("d").download_tree("", str(tmp_path / "out"))
    assert sorted(names) == ["one.txt", "two/three.txt"]
    assert (tmp_path / "out" / "two" / "three.txt").read_bytes() == b"2"


# ---- events ----------------------------------------------------------------

class FakeHTTP:
    def __init__(self, codes):
        self.codes = list(codes)
        self.calls = []

    def post(self, url, json, headers, timeout):
        self.calls.append({"json": json, "headers": headers})
        code = self.codes.pop(0) if self.codes else 202
        if isinstance(code, Exception):
            raise code
        return types.SimpleNamespace(status_code=code)


def sink(tmp_path, http, retries=2):
    return EventSink("8f6c", 1, url="http://icip/events", token="tok",
                     spool_path=str(tmp_path / "events.jsonl"), http=http,
                     sleep=lambda s: None, retries=retries)


def spool_lines(tmp_path):
    p = tmp_path / "events.jsonl"
    return p.read_text().splitlines() if p.exists() else []


def test_event_envelope_and_auth(tmp_path):
    http = FakeHTTP([202])
    assert sink(tmp_path, http).post("RUN_STARTED", {"a": 1}, key="k1")
    env = http.calls[0]["json"]
    assert env["type"] == "RUN_STARTED" and env["idempotencyKey"] == "k1"
    assert env["runId"] == "8f6c" and env["attempt"] == 1 and env["payload"] == {"a": 1}
    assert http.calls[0]["headers"]["Authorization"] == "Bearer tok"


def test_transient_failures_are_retried(tmp_path):
    http = FakeHTTP([503, requests.ConnectionError("down"), 202])
    assert sink(tmp_path, http).post("X", {})
    assert len(http.calls) == 3 and spool_lines(tmp_path) == []


def test_exhausted_retries_spool_and_drain_later(tmp_path):
    http = FakeHTTP([503, 503, 503])
    s = sink(tmp_path, http, retries=2)
    assert not s.post("X", {"n": 1}, key="dup-safe")
    assert len(spool_lines(tmp_path)) == 1
    http2 = FakeHTTP([202])
    s2 = EventSink("8f6c", 1, url="http://icip/events", spool_path=str(tmp_path / "events.jsonl"),
                   http=http2, sleep=lambda s: None)
    assert s2.drain() == 1
    assert spool_lines(tmp_path) == []
    assert http2.calls[0]["json"]["idempotencyKey"] == "dup-safe"


def test_rejected_event_is_dropped_not_spooled(tmp_path):
    http = FakeHTTP([400])
    assert not sink(tmp_path, http).post("X", {})
    assert len(http.calls) == 1 and spool_lines(tmp_path) == []


def test_conflict_counts_as_delivered(tmp_path):
    assert sink(tmp_path, FakeHTTP([409])).post("X", {})


def test_no_callback_url_spools(tmp_path):
    s = EventSink("8f6c", 1, url=None, spool_path=str(tmp_path / "events.jsonl"))
    assert not s.post("X", {})
    assert len(spool_lines(tmp_path)) == 1


# ---- metrics ---------------------------------------------------------------

def test_metrics_flush_at_point_limit():
    ev = FakeEvents()
    buf = MetricBuffer(ev, max_points=3, background=False)
    for i in range(3):
        buf.log("loss", 1.0 / (i + 1), i)
    (sent,) = ev.of("METRICS")
    assert [p["step"] for p in sent["payload"]["points"]] == [0, 1, 2]


def test_metrics_flush_by_age_with_injected_clock():
    now = [0.0]
    ev = FakeEvents()
    buf = MetricBuffer(ev, max_age=5.0, clock=lambda: now[0], background=False)
    buf.log("loss", 1.0, 0)
    now[0] = 6.0
    buf.log("loss", 0.9, 1)
    (sent,) = ev.of("METRICS")
    assert len(sent["payload"]["points"]) == 2


def test_metrics_nonfinite_values_become_null_and_close_flushes():
    ev = FakeEvents()
    buf = MetricBuffer(ev, background=False)
    buf.log("loss", float("nan"), 0)
    buf.close()
    assert ev.of("METRICS")[0]["payload"]["points"][0]["value"] is None


# ---- cache -----------------------------------------------------------------

def test_cache_key_is_deterministic_and_sensitive():
    base = cache_key("prepare", "src", "c1", "img", {"max_len": 128})
    assert base == cache_key("prepare", "src", "c1", "img", {"max_len": 128})
    assert base != cache_key("prepare", "src2", "c1", "img", {"max_len": 128})
    assert base != cache_key("prepare", "src", "c2", "img", {"max_len": 128})
    assert base != cache_key("prepare", "src", "c1", "img2", {"max_len": 128})
    assert base != cache_key("prepare", "src", "c1", "img", {"max_len": 256})


def test_cache_lookup_and_put_roundtrip():
    cache = StepCache(Store.open(new_bucket() + "/cache"))
    assert cache.lookup("abc") is None
    cache.put("abc", "s3://b/42/r1/steps/p/output", "r1")
    assert cache.lookup("abc") == {"outputUri": "s3://b/42/r1/steps/p/output", "producerRunId": "r1"}

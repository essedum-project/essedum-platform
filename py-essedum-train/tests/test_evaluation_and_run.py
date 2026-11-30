"""evaluate() gates and the run entry point's exit codes."""
import json
import os

import pytest

from essedum_train.errors import GateFailed, PermanentError
from essedum_train.evaluation import check_gates, compute_metrics, evaluate
from essedum_train.run import main
from essedum_train.runtime import install, uninstall
from tests.helpers import make_runtime, new_bucket


# ---- metrics ---------------------------------------------------------------

def test_compute_metrics_known_values():
    m = compute_metrics([1, 1, 0, 0], [1, 0, 0, 0])
    assert m["accuracy"] == 0.75
    # class 1: precision 1/1, recall 1/2; class 0: precision 2/3, recall 2/2
    assert round(m["precision"], 4) == round((1 + 2 / 3) / 2, 4)
    assert round(m["recall"], 4) == round((0.5 + 1) / 2, 4)


def test_compute_metrics_rejects_bad_input():
    with pytest.raises(PermanentError):
        compute_metrics([], [])
    with pytest.raises(PermanentError):
        compute_metrics([1], [1, 0])
    with pytest.raises(PermanentError):
        compute_metrics([1], [1], names=["auc"])


def test_check_gates_reports_each_failure():
    failures = check_gates({"accuracy": 0.7, "f1": 0.9},
                           [{"metric": "accuracy", "min": 0.8}, {"metric": "f1", "min": 0.5},
                            {"metric": "precision", "min": 0.1}])
    assert len(failures) == 2
    assert any("accuracy" in f for f in failures) and any("precision" in f for f in failures)


# ---- evaluate() ------------------------------------------------------------

@pytest.fixture
def rt(tmp_path):
    def build(gates):
        runtime = make_runtime(new_bucket(), str(tmp_path / "ws"), eval_gates=gates)
        install(runtime)
        return runtime
    yield build
    uninstall()


DATA = [(0, 0), (1, 1), (2, 0), (3, 1)]


def test_evaluate_passes_and_writes_report(rt):
    runtime = rt([{"metric": "accuracy", "min": 0.5}])
    values = evaluate(lambda x: x % 2, DATA, metrics=["accuracy"], target="memory://ckpt/1")
    # predictions 0,1,0,1 against labels 0,1,0,1 -> accuracy 1.0
    assert values == {"accuracy": 1.0}
    report = json.loads(runtime.run.child("eval").get_bytes("report.json"))
    assert report["passed"] is True and report["examples"] == 4
    (ev,) = runtime.events.of("EVALUATION")
    assert ev["payload"]["gatePassed"] is True
    assert any(e["payload"]["edges"][0]["relation"] == "EVALUATED" for e in runtime.events.of("LINEAGE"))


def test_evaluate_gate_failure_records_report_then_raises(rt):
    runtime = rt([{"metric": "accuracy", "min": 0.99}])
    with pytest.raises(GateFailed):
        evaluate(lambda x: 0, DATA, metrics=["accuracy"])
    report = json.loads(runtime.run.child("eval").get_bytes("report.json"))
    assert report["passed"] is False and report["failures"]


def test_evaluate_needs_a_callable(rt):
    rt([])
    with pytest.raises(PermanentError):
        evaluate(object(), DATA)


# ---- essedum_train.run exit codes -----------------------------------------

WF_MODULE = "wf_fixture"


@pytest.fixture
def run_env(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(os.path.dirname(__file__))
    base = {
        "ESSEDUM_STORAGE_BUCKET": new_bucket(),
        "ESSEDUM_PROJECT_ID": "42", "ESSEDUM_RUN_ID": "run-x", "ESSEDUM_ATTEMPT": "1",
        "ESSEDUM_WORKFLOW": f"{WF_MODULE}:workflow",
        "ESSEDUM_EVAL_GATES": '[{"metric": "accuracy", "min": 0.9}]',
        "ESSEDUM_WORKSPACE": str(tmp_path / "ws"),
        "ESSEDUM_SPOOL_DIR": str(tmp_path / "spool"),
    }

    def make(**over):
        e = {**base, **over}
        return e
    return make


@pytest.mark.parametrize("mode,code", [("ok", 0), ("perm", 42), ("gate", 43), ("boom", 1)])
def test_exit_codes(run_env, monkeypatch, mode, code):
    monkeypatch.setenv("WF_MODE", mode)
    assert main(run_env()) == code


def test_missing_identity_is_permanent(run_env):
    e = run_env()
    del e["ESSEDUM_RUN_ID"]
    assert main(e) == 42


def test_bad_workflow_reference_is_permanent(run_env):
    assert main(run_env(ESSEDUM_WORKFLOW="not-a-ref")) == 42
    assert main(run_env(ESSEDUM_WORKFLOW="wf_fixture:missing")) == 42


def test_run_finished_event_is_spooled_without_callback(run_env, monkeypatch, tmp_path):
    monkeypatch.setenv("WF_MODE", "ok")
    main(run_env())
    lines = (tmp_path / "spool" / "events.jsonl").read_text().splitlines()
    types = [json.loads(line)["type"] for line in lines]
    assert types[0] == "RUN_STARTED" and types[-1] == "RUN_FINISHED"
    assert json.loads(lines[-1])["payload"] == {"exitCode": 0, "status": "SUCCEEDED"}

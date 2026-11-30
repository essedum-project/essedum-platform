import requests

from executor.config import Config
from executor.reconciler import Reconciler, build_event
from tests.fakes import FakeTrainingClient

RUN = "8f6c1a2b-3d4e-5f60-7a8b-9c0d1e2f3a4b"
CB = "http://icip/api/aip/training/internal/runs/x/events"


class Resp:
    def __init__(self, code):
        self.status_code = code


class Recorder:
    def __init__(self, codes=None):
        self.calls = []
        self.codes = list(codes or [])

    def post(self, url, json, timeout, headers):
        self.calls.append({"url": url, "json": json, "headers": headers})
        return Resp(self.codes.pop(0) if self.codes else 202)


def seed(fake, state="RUNNING"):
    fake.create_run({"runId": RUN, "attempt": 1, "callbackUrl": CB, "callbackToken": "tok",
                     "image": "i", "entrypoint": ["x"], "resources": {}})
    fake.jobs["tr-8f6c1a2b-a1"]["state"] = state


def test_reports_state_with_run_token_and_idempotency_key():
    fake, http = FakeTrainingClient(), Recorder()
    seed(fake)
    rec = Reconciler(Config(), fake, http=http)
    assert rec.reconcile_once() == 1
    call = http.calls[0]
    assert call["url"] == CB
    assert call["headers"] == {"Authorization": "Bearer tok"}
    assert call["json"]["idempotencyKey"] == f"{RUN}:1:state:RUNNING"
    assert call["json"]["type"] == "EXECUTOR_STATE"


def test_unchanged_state_is_not_reposted():
    fake, http = FakeTrainingClient(), Recorder()
    seed(fake)
    rec = Reconciler(Config(), fake, http=http)
    rec.reconcile_once()
    assert rec.reconcile_once() == 0
    assert len(http.calls) == 1


def test_state_change_is_reported_again():
    fake, http = FakeTrainingClient(), Recorder()
    seed(fake)
    rec = Reconciler(Config(), fake, http=http)
    rec.reconcile_once()
    fake.jobs["tr-8f6c1a2b-a1"]["state"] = "SUCCEEDED"
    assert rec.reconcile_once() == 1
    assert http.calls[-1]["json"]["idempotencyKey"] == f"{RUN}:1:state:SUCCEEDED"


def test_rejected_report_is_retried_on_next_pass():
    fake, http = FakeTrainingClient(), Recorder(codes=[500, 202])
    seed(fake)
    rec = Reconciler(Config(), fake, http=http)
    assert rec.reconcile_once() == 0
    assert rec.reconcile_once() == 1


def test_network_error_does_not_raise():
    fake = FakeTrainingClient()
    seed(fake)

    class Down:
        def post(self, *a, **k):
            raise requests.ConnectionError("icip down")

    rec = Reconciler(Config(), fake, http=Down())
    assert rec.reconcile_once() == 0


def test_jobs_without_callback_are_skipped():
    fake, http = FakeTrainingClient(), Recorder()
    seed(fake)
    fake.jobs["tr-8f6c1a2b-a1"]["callbackUrl"] = None
    assert Reconciler(Config(), fake, http=http).reconcile_once() == 0
    assert http.calls == []


def test_event_payload_carries_no_secrets():
    fake = FakeTrainingClient()
    seed(fake)
    ev = build_event(fake.get_status("tr-8f6c1a2b-a1"))
    assert "tok" not in str(ev)

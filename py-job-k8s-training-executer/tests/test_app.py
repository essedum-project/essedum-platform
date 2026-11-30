import pytest

from executor.app import create_app
from executor.config import Config
from tests.fakes import FakeTrainingClient

RUN = "8f6c1a2b-3d4e-5f60-7a8b-9c0d1e2f3a4b"
TASK = "tr-8f6c1a2b-a1"


def body(**over):
    b = {
        "runId": RUN, "attempt": 1, "image": "essedum/train-hf:1.0",
        "entrypoint": ["python", "-m", "essedum_train.run"],
        "resources": {"gpus": 2, "gpuType": "A100"},
        "callbackUrl": "http://icip/api/aip/training/internal/runs/x/events",
        "callbackToken": "tok", "projectId": 42,
    }
    b.update(over)
    return b


@pytest.fixture
def fake():
    return FakeTrainingClient()


@pytest.fixture
def client(fake):
    app = create_app(cfg=Config(auth_enabled=False), client=fake, start_reconciler=False)
    app.config["TESTING"] = True
    return app.test_client()


def test_create_returns_202_with_task_id(client, fake):
    r = client.post("/training/runs", json=body())
    assert r.status_code == 202
    assert r.get_json() == {"taskId": TASK}
    assert fake.created[0]["runId"] == RUN


def test_create_rejects_non_object_body(client):
    r = client.post("/training/runs", data="nope", content_type="text/plain")
    assert r.status_code == 400
    assert r.mimetype == "application/problem+json"


def test_create_rejects_invalid_params_with_problem_details(client):
    r = client.post("/training/runs", json=body(attempt=0))
    assert r.status_code == 400
    assert r.get_json()["title"] == "Invalid request"


def test_duplicate_attempt_returns_same_task_id(client, fake):
    client.post("/training/runs", json=body())
    r = client.post("/training/runs", json=body())
    assert r.status_code == 202 and r.get_json() == {"taskId": TASK}
    assert len(fake.created) == 1


def test_status_and_404(client):
    client.post("/training/runs", json=body())
    r = client.get(f"/training/runs/{TASK}/status")
    assert r.status_code == 200 and r.get_json()["state"] == "PENDING"
    assert client.get("/training/runs/missing/status").status_code == 404


def test_stop_is_idempotent_202(client, fake):
    client.post("/training/runs", json=body())
    assert client.post(f"/training/runs/{TASK}/stop").status_code == 202
    assert client.post(f"/training/runs/{TASK}/stop").status_code == 202
    assert fake.stopped == [TASK, TASK]


def test_logs_stream_plain_text(client):
    client.post("/training/runs", json=body())
    r = client.get(f"/training/runs/{TASK}/logs?tail=100")
    assert r.status_code == 200
    assert r.mimetype == "text/plain"
    assert r.data == b"step 1\nstep 2\n"


def test_logs_404_for_unknown_task(client):
    assert client.get("/training/runs/missing/logs").status_code == 404


def test_capacity_and_health(client):
    assert client.get("/capacity").get_json()["freeGpus"] == 8
    assert client.get("/health").get_json() == {"kubernetesApi": "UP"}


def test_health_reports_503_when_cluster_unreachable(fake):
    def boom():
        raise RuntimeError("api down")
    fake.health = boom
    app = create_app(cfg=Config(auth_enabled=False), client=fake, start_reconciler=False)
    r = app.test_client().get("/health")
    assert r.status_code == 503 and r.get_json() == {"kubernetesApi": "DOWN"}


# ---- auth ------------------------------------------------------------

@pytest.fixture
def secured(fake):
    cfg = Config(auth_enabled=True, static_token="s3cret", jwks_url="")
    app = create_app(cfg=cfg, client=fake, start_reconciler=False)
    return app.test_client()


def test_missing_token_is_401(secured):
    assert secured.post("/training/runs", json=body()).status_code == 401


def test_wrong_token_is_401(secured):
    r = secured.post("/training/runs", json=body(), headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401


def test_valid_static_token_is_accepted(secured):
    r = secured.post("/training/runs", json=body(), headers={"Authorization": "Bearer s3cret"})
    assert r.status_code == 202


def test_fails_closed_without_any_verifier(fake):
    cfg = Config(auth_enabled=True, static_token="", jwks_url="")
    app = create_app(cfg=cfg, client=fake, start_reconciler=False)
    r = app.test_client().get("/capacity", headers={"Authorization": "Bearer anything"})
    assert r.status_code == 401


def test_health_is_unauthenticated_for_probes(secured):
    assert secured.get("/health").status_code in (200, 503)

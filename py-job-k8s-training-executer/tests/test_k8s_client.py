from unittest import mock

import pytest
from kubernetes.client.rest import ApiException

from executor.config import Config
from executor.k8s import K8sTrainingClient
from tests.test_jobspec import request

TASK = "tr-8f6c1a2b-a1"


@pytest.fixture
def kube():
    api = mock.MagicMock()
    api.sanitize_for_serialization.side_effect = lambda o: o
    created = {"metadata": {"name": TASK, "uid": "uid-123"}}
    api.batch = mock.MagicMock()
    api.batch.create_namespaced_job.return_value = created
    api.core = mock.MagicMock()
    client = K8sTrainingClient(Config(storage_access_key="AK", storage_secret_key="SK"), api=api)
    # Route the wrapper's API objects to the mocks.
    client.batch, client.core = api.batch, api.core
    return client


def test_create_orders_secrets_then_job_then_owner_refs(kube):
    order = []
    kube.core.create_namespaced_secret.side_effect = lambda *a, **k: order.append("secret")
    kube.batch.create_namespaced_job.side_effect = lambda *a, **k: (order.append("job"),
                                                                    {"metadata": {"name": TASK, "uid": "u"}})[1]
    kube.core.patch_namespaced_secret.side_effect = lambda *a, **k: order.append("owner")

    assert kube.create_run(request()) == TASK
    assert order == ["secret", "secret", "job", "owner", "owner"]

    patch = kube.core.patch_namespaced_secret.call_args_list[0].args[2]
    ref = patch["metadata"]["ownerReferences"][0]
    assert ref["kind"] == "Job" and ref["name"] == TASK and ref["uid"] == "u"


def test_storage_credentials_come_from_executor_config_not_request(kube):
    kube.create_run(request())
    secret = kube.core.create_namespaced_secret.call_args_list[1].args[1]
    assert secret["stringData"] == {"access_key": "AK", "secret_key": "SK"}


def test_existing_job_is_idempotent_success(kube):
    kube.batch.create_namespaced_job.side_effect = ApiException(status=409)
    assert kube.create_run(request()) == TASK


def test_existing_secret_is_replaced_not_fatal(kube):
    kube.core.create_namespaced_secret.side_effect = [ApiException(status=409), None, None]
    assert kube.create_run(request()) == TASK
    kube.core.replace_namespaced_secret.assert_called_once()


def test_invalid_request_never_touches_cluster(kube):
    with pytest.raises(ValueError):
        kube.create_run(request(attempt=0))
    kube.core.create_namespaced_secret.assert_not_called()
    kube.batch.create_namespaced_job.assert_not_called()


def test_stop_treats_missing_job_as_success(kube):
    kube.batch.delete_namespaced_job.side_effect = ApiException(status=404)
    kube.stop(TASK)  # must not raise


def test_stop_uses_foreground_propagation(kube):
    kube.stop(TASK)
    kwargs = kube.batch.delete_namespaced_job.call_args.kwargs
    assert kwargs["propagation_policy"] == "Foreground"


def test_get_status_404_maps_to_not_found(kube):
    from executor.k8s import NotFound
    kube.batch.read_namespaced_job.side_effect = ApiException(status=404)
    with pytest.raises(NotFound):
        kube.get_status(TASK)


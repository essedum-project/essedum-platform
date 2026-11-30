"""Thin wrapper over the kubernetes Python client.

This is the only module that talks to the cluster API. Everything it returns
is a plain dict (sanitized), so the pure modules can be tested without a cluster.
"""
import base64
import logging
from typing import Any, Dict, Iterator, List, Optional

from kubernetes import client, config as kube_config
from kubernetes.client.rest import ApiException

from .capacity import compute_capacity
from .config import Config
from .jobspec import render_job, render_secrets, storage_secret_name, token_secret_name
from .status import map_status

log = logging.getLogger(__name__)
MANAGED_LABEL = "essedum/run"


def _env_value(job: Dict[str, Any], name: str) -> Optional[str]:
    for c in (job.get("spec") or {}).get("template", {}).get("spec", {}).get("containers") or []:
        for e in c.get("env") or []:
            if e.get("name") == name:
                return e.get("value")
    return None


class NotFound(Exception):
    pass


def load_kube_config(path: str = "") -> None:
    if path:
        kube_config.load_kube_config(config_file=path)
        return
    try:
        kube_config.load_incluster_config()
    except kube_config.ConfigException:
        kube_config.load_kube_config()


class K8sTrainingClient:
    def __init__(self, cfg: Config, api: Optional[client.ApiClient] = None):
        self.cfg = cfg
        self.api = api or client.ApiClient()
        self.batch = client.BatchV1Api(self.api)
        self.core = client.CoreV1Api(self.api)

    # ---- helpers -------------------------------------------------------
    def _plain(self, obj: Any) -> Dict[str, Any]:
        return self.api.sanitize_for_serialization(obj)

    def _wrap(self, exc: ApiException, what: str):
        if exc.status == 404:
            raise NotFound(what) from exc
        raise

    def _get_job(self, task_id: str) -> Dict[str, Any]:
        try:
            return self._plain(self.batch.read_namespaced_job(task_id, self.cfg.namespace))
        except ApiException as e:
            self._wrap(e, task_id)

    def _pod_for_job(self, task_id: str) -> Optional[Dict[str, Any]]:
        pods = self.core.list_namespaced_pod(
            self.cfg.namespace, label_selector=f"job-name={task_id}")
        items = [self._plain(p) for p in pods.items]
        if not items:
            return None
        # Prefer the newest pod (a Job with backoffLimit 0 has one, but be safe).
        return sorted(items, key=lambda p: p["metadata"].get("creationTimestamp") or "")[-1]

    # ---- training contract ---------------------------------------------
    def create_run(self, body: Dict[str, Any]) -> str:
        """Create token + storage Secrets, then the Job, then attach owner refs.

        Returns taskId (the Job name). Idempotency: a 409 from the Job create
        means this attempt already exists and is returned as-is.
        """
        job = render_job(body, self.cfg)
        name = job["metadata"]["name"]
        token_secret, storage_secret = render_secrets(
            name, self.cfg, token=body["callbackToken"],
            access_key=self.cfg.storage_access_key, secret_key=self.cfg.storage_secret_key)
        for sec in (token_secret, storage_secret):
            try:
                self.core.create_namespaced_secret(self.cfg.namespace, sec)
            except ApiException as e:
                if e.status != 409:
                    raise
                self.core.replace_namespaced_secret(sec["metadata"]["name"], self.cfg.namespace, sec)
        try:
            created = self._plain(self.batch.create_namespaced_job(self.cfg.namespace, job))
        except ApiException as e:
            if e.status == 409:
                return name
            raise
        owner = [{"apiVersion": "batch/v1", "kind": "Job", "name": name,
                  "uid": created["metadata"]["uid"], "controller": False,
                  "blockOwnerDeletion": True}]
        for sec_name in (token_secret_name(name), storage_secret_name(name)):
            self.core.patch_namespaced_secret(
                sec_name, self.cfg.namespace, {"metadata": {"ownerReferences": owner}})
        return name

    def get_status(self, task_id: str) -> Dict[str, Any]:
        job = self._get_job(task_id)
        return {"taskId": task_id, **map_status(job, self._pod_for_job(task_id))}

    def stop(self, task_id: str) -> None:
        try:
            self.batch.delete_namespaced_job(
                task_id, self.cfg.namespace, propagation_policy="Foreground")
        except ApiException as e:
            if e.status != 404:  # already gone is a successful stop
                raise

    def logs(self, task_id: str, tail: Optional[int] = None,
             follow: bool = False) -> Iterator[bytes]:
        pod = self._pod_for_job(task_id)
        if not pod:
            raise NotFound(task_id)
        kwargs: Dict[str, Any] = {"container": "trainer", "follow": follow,
                                  "_preload_content": False}
        if tail:
            kwargs["tail_lines"] = int(tail)
        try:
            resp = self.core.read_namespaced_pod_log(
                pod["metadata"]["name"], self.cfg.namespace, **kwargs)
        except ApiException as e:
            self._wrap(e, task_id)
        try:
            for chunk in resp.stream(decode_content=False):
                yield chunk
        finally:
            resp.release_conn()

    # ---- capacity, health, reconciliation -------------------------------
    def capacity(self) -> Dict[str, Any]:
        nodes = self.core.list_node().items
        pods = self.core.list_pod_for_all_namespaces(field_selector="status.phase!=Succeeded,status.phase!=Failed").items
        return compute_capacity([self._plain(n) for n in nodes],
                                [self._plain(p) for p in pods], self.cfg.gpu_pool_label)

    def health(self) -> Dict[str, Any]:
        self.core.get_api_resources()  # cheap call that exercises the API server
        return {"kubernetesApi": "UP"}

    def list_managed_jobs(self) -> List[Dict[str, Any]]:
        """All Jobs this executor owns in the namespace, with contract status."""
        jobs = self.batch.list_namespaced_job(
            self.cfg.namespace, label_selector=MANAGED_LABEL).items
        out = []
        for j in jobs:
            pj = self._plain(j)
            labels = pj["metadata"].get("labels") or {}
            name = pj["metadata"]["name"]
            out.append({"taskId": name, "runId": labels.get(MANAGED_LABEL),
                        "attempt": int(labels.get("essedum/attempt", 0)),
                        "callbackUrl": _env_value(pj, "ESSEDUM_CALLBACK_URL"),
                        **map_status(pj, self._pod_for_job(name))})
        return out

    def callback_token(self, task_id: str) -> Optional[str]:
        """Per-run callback token, read from the Secret this executor created."""
        try:
            sec = self.core.read_namespaced_secret(token_secret_name(task_id), self.cfg.namespace)
        except ApiException as e:
            if e.status == 404:
                return None
            raise
        raw = (sec.data or {}).get("token")
        return base64.b64decode(raw).decode() if raw else None

    def delete_job(self, task_id: str) -> None:
        self.stop(task_id)

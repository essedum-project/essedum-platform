"""Thin wrapper over the Kubernetes API: create / status / stop / logs / capacity / health."""
import logging
import threading
import time

from kubernetes import client, config as kconfig
from kubernetes.client.rest import ApiException

import config as C
import jobspec
import status as status_map

log = logging.getLogger(__name__)


class NotFound(Exception):
    pass


class K8sService:
    def __init__(self, batch=None, core=None):
        if batch is None:
            try:
                kconfig.load_incluster_config()
            except kconfig.ConfigException:
                kconfig.load_kube_config()
            batch, core = client.BatchV1Api(), client.CoreV1Api()
        self.batch, self.core = batch, core
        self._cap_lock, self._cap, self._cap_ts = threading.Lock(), None, 0.0

    # ---- create -------------------------------------------------------
    def create_run(self, req: dict) -> dict:
        name = jobspec.job_name(req["run_id"], req["attempt"])
        labels = {C.L_RUN: req["run_id"], C.L_PROJECT: req["project"], C.L_ATTEMPT: str(req["attempt"])}
        run_secret, storage_secret = jobspec.build_secrets(req, name, labels)
        job = jobspec.build_job(req, name, labels)
        ns = C.NAMESPACE
        try:
            self.batch.read_namespaced_job(name, ns)
            return {"taskId": name, "created": False}  # idempotent resubmit
        except ApiException as e:
            if e.status != 404:
                raise
        created_secrets = []
        try:
            for s in (run_secret, storage_secret):
                self.core.create_namespaced_secret(ns, s)
                created_secrets.append(s.metadata.name)
            created = self.batch.create_namespaced_job(ns, job)
            # Secrets are owned by the Job so they are garbage-collected with it.
            owner = client.V1OwnerReference(api_version="batch/v1", kind="Job", name=name,
                                            uid=created.metadata.uid, block_owner_deletion=True)
            for sn in created_secrets:
                self.core.patch_namespaced_secret(sn, ns, {"metadata": {"ownerReferences": [_owner_dict(owner)]}})
        except ApiException as e:
            if e.status == 409:  # lost a race with another replica: Job exists
                self._cleanup_orphans(name, created_secrets, job_created=False)
                return {"taskId": name, "created": False}
            self._cleanup_orphans(name, created_secrets, job_created=False)
            raise
        return {"taskId": name, "created": True}

    def _cleanup_orphans(self, name, secret_names, job_created):
        # Only secrets we just created and that no Job owns yet.
        try:
            self.batch.read_namespaced_job(name, C.NAMESPACE)
            return
        except ApiException:
            pass
        for sn in secret_names:
            try:
                self.core.delete_namespaced_secret(sn, C.NAMESPACE)
            except ApiException:
                pass

    # ---- status -------------------------------------------------------
    def _job(self, task_id):
        try:
            return self.batch.read_namespaced_job(task_id, C.NAMESPACE)
        except ApiException as e:
            if e.status == 404:
                raise NotFound(task_id)
            raise

    def _pods(self, task_id):
        return self.core.list_namespaced_pod(C.NAMESPACE, label_selector=f"job-name={task_id}").items

    def status(self, task_id: str) -> dict:
        return status_map.compute(self._job(task_id), self._pods(task_id))

    def list_tasks(self) -> list:
        """Every Job this executor created (label essedum/run). ICIP compares them with its active runs to find orphans."""
        jobs = self.batch.list_namespaced_job(C.NAMESPACE, label_selector=C.L_RUN).items
        out = []
        for j in jobs:
            labels = j.metadata.labels or {}
            ts = j.metadata.creation_timestamp
            out.append({
                "taskId": j.metadata.name,
                "runId": labels.get(C.L_RUN),
                "attempt": int(labels.get(C.L_ATTEMPT, 1)),
                "createdAt": ts.isoformat().replace("+00:00", "Z") if ts else None,
            })
        return out

    # ---- stop ---------------------------------------------------------
    def stop(self, task_id: str):
        try:
            self.batch.delete_namespaced_job(task_id, C.NAMESPACE, propagation_policy="Foreground")
        except ApiException as e:
            if e.status == 404:
                raise NotFound(task_id)
            raise

    # ---- logs ---------------------------------------------------------
    def log_stream(self, task_id: str, follow: bool, tail):
        self._job(task_id)
        pods = self._pods(task_id)
        if not pods:
            raise NotFound("no pod yet")
        pod = max(pods, key=lambda p: p.metadata.creation_timestamp.timestamp())
        trainer = next((s for s in pod.status.container_statuses or [] if s.name == C.TRAINER), None)
        trainer_started = trainer and trainer.state and (trainer.state.running or trainer.state.terminated)
        container = C.TRAINER if trainer_started else C.FETCHER
        kwargs = dict(container=container, follow=follow, _preload_content=False)
        if tail is not None:
            kwargs["tail_lines"] = tail
        resp = self.core.read_namespaced_pod_log(pod.metadata.name, C.NAMESPACE, **kwargs)

        def gen():
            try:
                for chunk in resp.stream(amt=4096):
                    yield chunk
            finally:
                resp.release_conn()
        return gen()

    # ---- capacity -----------------------------------------------------
    def capacity(self) -> dict:
        with self._cap_lock:
            if self._cap is None or time.time() - self._cap_ts > C.CAPACITY_CACHE_SECONDS:
                self._cap, self._cap_ts = self._compute_capacity(), time.time()
            return self._cap

    def _compute_capacity(self) -> dict:
        nodes = self.core.list_node(label_selector=C.GPU_POOL_LABEL).items
        by_node = {}
        for n in nodes:
            lab = n.metadata.labels or {}
            gpus = int((n.status.allocatable or {}).get("nvidia.com/gpu", 0))
            by_node[n.metadata.name] = {"pool": lab[C.GPU_POOL_LABEL], "gpuType": lab.get(C.GPU_TYPE_LABEL, lab[C.GPU_POOL_LABEL]),
                                        "allocatable": gpus, "used": 0}
        pods = self.core.list_pod_for_all_namespaces(
            field_selector="status.phase!=Succeeded,status.phase!=Failed").items
        for p in pods:
            node = by_node.get(p.spec.node_name)
            if node:
                node["used"] += sum(int(((c.resources and c.resources.limits) or {}).get("nvidia.com/gpu", 0))
                                    for c in p.spec.containers)
        pools = {}
        for n in by_node.values():
            e = pools.setdefault((n["pool"], n["gpuType"]),
                                 {"pool": n["pool"], "gpuType": n["gpuType"], "nodes": 0, "allocatable": 0, "used": 0})
            e["nodes"] += 1
            e["allocatable"] += n["allocatable"]
            e["used"] += n["used"]
        out = list(pools.values())
        for e in out:
            e["available"] = max(e["allocatable"] - e["used"], 0)
        # Contract v1 (ICIP CapacityCache / ExecutorDtos.Capacity): totals across pools, plus the per-pool detail.
        return {"totalGpus": sum(e["allocatable"] for e in out),
                "freeGpus": sum(e["available"] for e in out),
                "pools": out}

    # ---- health -------------------------------------------------------
    def health(self) -> dict:
        res = {}
        try:
            self.batch.list_namespaced_job(C.NAMESPACE, limit=1)
            res["kubernetes"] = {"ok": True}
        except Exception as e:
            res["kubernetes"] = {"ok": False, "error": type(e).__name__}
        try:
            import boto3
            s3 = boto3.client("s3", endpoint_url=C.STORAGE_ENDPOINT or None, region_name=C.STORAGE_REGION,
                              aws_access_key_id=C.STORAGE_ACCESS_KEY or None,
                              aws_secret_access_key=C.STORAGE_SECRET_KEY or None)
            s3.head_bucket(Bucket=C.STORAGE_BUCKET)
            res["objectStorage"] = {"ok": True}
        except Exception as e:
            res["objectStorage"] = {"ok": False, "error": type(e).__name__}
        res["ok"] = all(v["ok"] for v in res.values())
        return res


def _owner_dict(o):
    return {"apiVersion": o.api_version, "kind": o.kind, "name": o.name, "uid": o.uid,
            "blockOwnerDeletion": o.block_owner_deletion}

"""Thin wrapper over the Kubernetes API: create / status / stop / logs / capacity / health."""
import json
import logging
import threading
import time
import urllib.parse
import urllib.request

from kubernetes import client, config as kconfig
from kubernetes.client.rest import ApiException
from kubernetes.utils import parse_quantity

import config as C
import jobspec
import status as status_map

log = logging.getLogger(__name__)


class NotFound(Exception):
    pass


class K8sService:
    def __init__(self, batch=None, core=None, version=None, api_host=None, custom=None):
        if batch is None:
            try:
                kconfig.load_incluster_config()
            except kconfig.ConfigException:
                kconfig.load_kube_config()
            batch, core, version = client.BatchV1Api(), client.CoreV1Api(), client.VersionApi()
            custom = client.CustomObjectsApi()  # metrics.k8s.io
            api_host = client.Configuration.get_default_copy().host
        self.batch, self.core, self.version, self.api_host = batch, core, version, api_host
        self.custom = custom
        self._cap_lock, self._cap, self._cap_ts = threading.Lock(), None, 0.0
        self._info_lock, self._info, self._info_ts = threading.Lock(), None, 0.0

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

    # ---- cluster info ---------------------------------------------------
    def cluster_info(self) -> dict:
        """Live server, node and node-pool view of the cluster (AKS or any K8s) for the MTaaS wizard."""
        with self._info_lock:
            if self._info is None or time.time() - self._info_ts > C.CAPACITY_CACHE_SECONDS:
                self._info, self._info_ts = self._compute_cluster_info(), time.time()
            return self._info

    def _compute_cluster_info(self) -> dict:
        nodes = self.core.list_node().items
        pods = self.core.list_pod_for_all_namespaces(
            field_selector="status.phase!=Succeeded,status.phase!=Failed").items
        used = {}
        for p in pods:
            if not p.spec.node_name:
                continue
            u = used.setdefault(p.spec.node_name, {"cpu": 0.0, "memory": 0.0, "gpus": 0})
            for c in p.spec.containers or []:
                res = c.resources
                req = (res and res.requests) or {}
                lim = (res and res.limits) or {}
                u["cpu"] += _qty(req.get("cpu"))
                u["memory"] += _qty(req.get("memory"))
                u["gpus"] += int(_qty(lim.get("nvidia.com/gpu")))

        out_nodes = []
        for n in nodes:
            lab = n.metadata.labels or {}
            alloc = n.status.allocatable or {}
            info = n.status.node_info
            gpus = int(_qty(alloc.get("nvidia.com/gpu")))
            u = used.get(n.metadata.name, {"cpu": 0.0, "memory": 0.0, "gpus": 0})
            out_nodes.append({
                "name": n.metadata.name,
                "pool": _pool_of(lab),
                "gpuType": (lab.get(C.GPU_TYPE_LABEL) or lab.get(C.GPU_POOL_LABEL)) if gpus else None,
                "instanceType": lab.get("node.kubernetes.io/instance-type") or lab.get("beta.kubernetes.io/instance-type"),
                "zone": lab.get("topology.kubernetes.io/zone"),
                "ready": any(c.type == "Ready" and c.status == "True" for c in (n.status.conditions or [])),
                "schedulable": not bool(n.spec and n.spec.unschedulable),
                "kubeletVersion": info.kubelet_version if info else None,
                "osImage": info.os_image if info else None,
                "containerRuntime": info.container_runtime_version if info else None,
                "cpu": round(_qty(alloc.get("cpu")), 2),
                "cpuRequested": round(u["cpu"], 2),
                "memoryGi": round(_qty(alloc.get("memory")) / 2**30, 1),
                "memoryRequestedGi": round(u["memory"] / 2**30, 1),
                "gpus": gpus,
                "gpusUsed": min(u["gpus"], gpus),
            })

        pools = {}
        for n in out_nodes:
            e = pools.setdefault(n["pool"], {"pool": n["pool"], "instanceType": n["instanceType"], "gpuTypes": set(),
                                             "nodes": 0, "readyNodes": 0, "cpu": 0.0, "memoryGi": 0.0,
                                             "gpus": 0, "gpusUsed": 0})
            e["nodes"] += 1
            e["readyNodes"] += 1 if n["ready"] else 0
            e["cpu"] += n["cpu"]
            e["memoryGi"] += n["memoryGi"]
            e["gpus"] += n["gpus"]
            e["gpusUsed"] += n["gpusUsed"]
            if n["gpuType"]:
                e["gpuTypes"].add(n["gpuType"])
        pool_list = []
        for e in pools.values():
            e["gpuTypes"] = sorted(e["gpuTypes"])
            e["cpu"], e["memoryGi"] = round(e["cpu"], 2), round(e["memoryGi"], 1)
            e["gpusFree"] = max(e["gpus"] - e["gpusUsed"], 0)
            pool_list.append(e)
        pool_list.sort(key=lambda e: e["pool"])

        server = {"clusterName": C.CLUSTER_NAME or None, "apiServer": self.api_host, "namespace": C.NAMESPACE,
                  "version": None, "platform": None}
        if self.version is not None:
            try:
                v = self.version.get_code()
                server["version"], server["platform"] = v.git_version, v.platform
            except Exception as e:  # version is informative only
                log.warning("kubernetes version lookup failed: %s", type(e).__name__)

        total_gpus = sum(n["gpus"] for n in out_nodes)
        return {
            "server": server,
            "nodeCount": len(out_nodes),
            "readyNodes": sum(1 for n in out_nodes if n["ready"]),
            "totalCpu": round(sum(n["cpu"] for n in out_nodes), 2),
            "totalMemoryGi": round(sum(n["memoryGi"] for n in out_nodes), 1),
            "totalGpus": total_gpus,
            "freeGpus": max(total_gpus - sum(n["gpusUsed"] for n in out_nodes), 0),
            "gpuTypes": sorted({t for p in pool_list for t in p["gpuTypes"]}),
            "pools": pool_list,
            "nodes": sorted(out_nodes, key=lambda n: n["name"]),
            "usage": self._usage(nodes),
            "fetchedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }

    def _usage(self, nodes) -> dict:
        """Live usage block. A value is None when its source is unavailable, never a guess."""
        cpu_used, mem_used = self._node_usage()
        vram_total, vram_used = self._gpu_vram(nodes)
        return {"cpuUsedCores": cpu_used, "memoryUsedGi": mem_used,
                "gpuVramTotalGi": vram_total, "gpuVramUsedGi": vram_used}

    def _node_usage(self):
        """(cpu cores, memory GiB) actually in use across nodes, from metrics.k8s.io (metrics-server)."""
        if self.custom is None:
            return None, None
        try:
            items = self.custom.list_cluster_custom_object("metrics.k8s.io", "v1beta1", "nodes").get("items", [])
        except Exception as e:  # metrics-server missing, RBAC denied, API not ready
            log.warning("node metrics unavailable: %s", type(e).__name__)
            return None, None
        if not items:
            return None, None
        cpu = sum(_qty((i.get("usage") or {}).get("cpu")) for i in items)
        mem = sum(_qty((i.get("usage") or {}).get("memory")) for i in items)
        return round(cpu, 2), round(mem / 2**30, 1)

    def _gpu_vram(self, nodes):
        """(total GiB, used GiB). Total from the GPU memory node label; used from DCGM via Prometheus when configured."""
        total_mib = 0.0
        for n in nodes:
            gpus = int(_qty((n.status.allocatable or {}).get("nvidia.com/gpu")))
            per_gpu = _qty((n.metadata.labels or {}).get(C.GPU_MEMORY_LABEL))
            if gpus and per_gpu:
                total_mib += gpus * per_gpu
        if total_mib <= 0:
            return None, None
        return round(total_mib / 1024, 1), self._vram_used()

    @staticmethod
    def _vram_used():
        if not C.PROMETHEUS_URL:
            return None
        try:
            url = C.PROMETHEUS_URL + "/api/v1/query?" + urllib.parse.urlencode({"query": C.VRAM_USED_QUERY})
            with urllib.request.urlopen(url, timeout=3) as r:  # nosec B310 - operator-configured URL
                result = json.load(r)["data"]["result"]
            return round(float(result[0]["value"][1]) / 1024, 1) if result else None
        except Exception as e:
            log.warning("GPU VRAM usage unavailable: %s", type(e).__name__)
            return None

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


def _qty(value) -> float:
    """Kubernetes quantity ("4", "3920m", "16Gi") as a float; missing or malformed counts as 0."""
    if value in (None, ""):
        return 0.0
    try:
        return float(parse_quantity(value))
    except (ValueError, TypeError):
        return 0.0


def _pool_of(labels: dict) -> str:
    for key in [C.GPU_POOL_LABEL, *C.NODE_POOL_LABELS]:
        if labels.get(key):
            return labels[key]
    return "default"

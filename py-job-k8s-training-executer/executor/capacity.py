"""GPU capacity per node pool, computed from node allocatable minus pod limits."""
from typing import Any, Dict, Iterable

from .jobspec import GPU_RESOURCE


def _qty(v: Any) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def compute_capacity(nodes: Iterable[Dict[str, Any]], pods: Iterable[Dict[str, Any]],
                     pool_label: str,
                     gpu_type_label: str = "nvidia.com/gpu.product") -> Dict[str, Any]:
    pools: Dict[str, Dict[str, Any]] = {}
    node_pool: Dict[str, str] = {}
    for n in nodes:
        labels = n["metadata"].get("labels") or {}
        alloc = _qty(((n.get("status") or {}).get("allocatable") or {}).get(GPU_RESOURCE))
        pool = labels.get(pool_label)
        if not pool or not alloc:
            continue
        node_pool[n["metadata"]["name"]] = pool
        p = pools.setdefault(pool, {"pool": pool, "gpuType": labels.get(gpu_type_label),
                                    "allocatable": 0, "inUse": 0})
        p["allocatable"] += alloc
    for pod in pods:
        if (pod.get("status") or {}).get("phase") in ("Succeeded", "Failed"):
            continue
        pool = node_pool.get((pod.get("spec") or {}).get("nodeName"))
        if not pool:
            continue  # not bound to a GPU node, so not consuming capacity
        for c in pod["spec"].get("containers") or []:
            limits = (c.get("resources") or {}).get("limits") or {}
            pools[pool]["inUse"] += _qty(limits.get(GPU_RESOURCE))
    for p in pools.values():
        p["free"] = max(p["allocatable"] - p["inUse"], 0)
    return {"pools": list(pools.values()),
            "freeGpus": sum(p["free"] for p in pools.values()),
            "totalGpus": sum(p["allocatable"] for p in pools.values())}

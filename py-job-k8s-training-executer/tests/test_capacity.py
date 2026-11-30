from executor.capacity import compute_capacity

POOL = "essedum/gpu-pool"


def node(name, pool, gpus, gpu_type="NVIDIA-A100-SXM4-80GB"):
    labels = {POOL: pool, "nvidia.com/gpu.product": gpu_type} if pool else {}
    return {"metadata": {"name": name, "labels": labels},
            "status": {"allocatable": {"nvidia.com/gpu": str(gpus), "cpu": "64"}}}


def pod(node_name, gpus, phase="Running"):
    return {"status": {"phase": phase},
            "spec": {"nodeName": node_name,
                     "containers": [{"resources": {"limits": {"nvidia.com/gpu": str(gpus)}}}]}}


def test_sums_allocatable_minus_bound_pod_limits_per_pool():
    nodes = [node("a1", "a100", 8), node("a2", "a100", 8), node("h1", "h100", 4)]
    pods = [pod("a1", 2), pod("a1", 2), pod("h1", 4)]
    out = compute_capacity(nodes, pods, POOL)
    by = {p["pool"]: p for p in out["pools"]}
    assert by["a100"] == {"pool": "a100", "gpuType": "NVIDIA-A100-SXM4-80GB",
                          "allocatable": 16, "inUse": 4, "free": 12}
    assert by["h100"]["free"] == 0
    assert out["freeGpus"] == 12 and out["totalGpus"] == 20


def test_terminal_pods_do_not_consume_gpus():
    nodes = [node("a1", "a100", 8)]
    pods = [pod("a1", 8, phase="Succeeded"), pod("a1", 8, phase="Failed")]
    assert compute_capacity(nodes, pods, POOL)["freeGpus"] == 8


def test_unbound_pending_pods_do_not_consume_gpus():
    nodes = [node("a1", "a100", 8)]
    assert compute_capacity(nodes, [pod(None, 4, phase="Pending")], POOL)["freeGpus"] == 8


def test_nodes_without_pool_label_or_gpus_are_ignored():
    nodes = [node("cpu1", None, 0), node("nogpu", "a100", 0)]
    out = compute_capacity(nodes, [], POOL)
    assert out["pools"] == [] and out["freeGpus"] == 0


def test_overcommitted_pool_reports_zero_free_not_negative():
    nodes = [node("a1", "a100", 2)]
    assert compute_capacity(nodes, [pod("a1", 4)], POOL)["pools"][0]["free"] == 0

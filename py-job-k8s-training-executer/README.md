# py-job-k8s-training-executer

Kubernetes GPU training executor for Essedum MTaaS. It implements **training contract v1**: it creates a GPU Job for each run attempt, reports pod and Job state, streams logs, and reports cluster GPU capacity.

It holds no durable state. ICIP owns run state, quotas and lineage. Kubernetes is the runtime truth.

## Contract (v1)

| Method and path | Behaviour |
|---|---|
| `POST /training/runs` | Creates the token and storage Secrets, then the Job. Returns `202 {taskId}`. Re-submitting an existing attempt is idempotent and returns the same `taskId`. |
| `GET /training/runs/{taskId}/status` | `{state, podPhase, reason, exitCode, startedAt, finishedAt}` |
| `POST /training/runs/{taskId}/stop` | Deletes the Job with Foreground propagation. Idempotent. |
| `GET /training/runs/{taskId}/logs?follow&tail` | Chunked plain-text log stream from the `trainer` container |
| `GET /capacity` | GPUs allocatable and in use per node pool and GPU type |
| `GET /health` | `200` when the Kubernetes API answers, `503` otherwise. Unauthenticated, for probes. |
| `GET /metrics` | Prometheus metrics |

`taskId` is the Job name, `tr-<first 8 hex of runId>-a<attempt>`.

Errors use RFC 7807 problem details.

### Status mapping

| Kubernetes signal | State |
|---|---|
| Pod pending, unschedulable | `PENDING` (reason `Unschedulable`) |
| Init container running | `PREPARING` |
| Trainer running | `RUNNING` |
| Job `Complete` | `SUCCEEDED` |
| Trainer exit code 42, or `PodFailurePolicy` | `FAILED_PERMANENT` |
| Other failures, OOM, eviction, deadline | `FAILED_RETRYABLE` (reason `OOM`, `EVICTED`, `DEADLINE_EXCEEDED`, ...) |

`CANCELLED` is set by the stop call, not inferred from Kubernetes state.

## Reconciliation

Every `RECONCILE_INTERVAL` seconds (default 60), and once at startup, the executor lists its Jobs. For each run whose state changed, it posts an `EXECUTOR_STATE` event to that run's `ESSEDUM_CALLBACK_URL`, authenticated with the per-run token from the Secret. Each event has an `idempotencyKey` (`runId:attempt:state:STATE`). A rejected or failed post is retried on the next pass.

## Security

- Callers must present a service token. This is a Keycloak client-credentials JWT, verified against `JWKS_URL` with audience `JWT_AUDIENCE` (default `essedum-training-executor`). `STATIC_SERVICE_TOKEN` is for dev and kind only.
- With auth enabled and no verifier configured, every protected call returns `401`. It fails closed.
- Storage credentials come from executor config (`STORAGE_ACCESS_KEY`, `STORAGE_SECRET_KEY`). They are copied into a per-run Secret with an owner reference to the Job, so they are deleted with it. The request body never carries them.
- Trainer pods run non-root, with a read-only root filesystem and all capabilities dropped. Only `/workspace`, `/tmp` and `/dev/shm` are writable.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `TRAINING_NAMESPACE` | `essedum-training` | Namespace for Jobs and Secrets |
| `GPU_POOL_LABEL` | `essedum/gpu-pool` | Node label that selects a GPU pool |
| `DEFAULT_GPU_POOL` | `a100` | Pool used when the request names none |
| `STORAGE_ENDPOINT`, `STORAGE_BUCKET` | MinIO service, `essedum-training` | Object storage |
| `STORAGE_ACCESS_KEY`, `STORAGE_SECRET_KEY` | empty | Storage credentials for pods |
| `FETCHER_IMAGE` | `essedum/train-fetcher:1.0` | Init container that pulls inputs |
| `MAX_JOB_SECONDS` | `86400` | `activeDeadlineSeconds` |
| `JOB_TTL_SECONDS` | `3600` | `ttlSecondsAfterFinished` |
| `CPU_ONLY` | `false` | Drops GPU limits and scheduling, for laptops and kind |
| `RECONCILE_INTERVAL` | `60` | Seconds between reconciliation passes |
| `AUTH_ENABLED` | `true` | Set `false` only for local experiments |
| `JWKS_URL`, `JWT_ISSUER`, `JWT_AUDIENCE` | | Token verification |
| `STATIC_SERVICE_TOKEN` | empty | Dev-only static bearer token |
| `KUBECONFIG_PATH` | empty | Empty means in-cluster, then default kubeconfig |

## Kubernetes permissions

The executor's ServiceAccount needs a Role in the training namespace with `jobs` (`create`, `get`, `list`, `watch`, `delete`), `pods` and `pods/log` (`get`, `list`, `watch`), and `secrets` (`create`, `get`, `patch`, `replace`, `delete`).

Capacity needs a ClusterRole with `nodes` (`get`, `list`, `watch`). It also needs cluster-wide `pods` (`list`), because other workloads on a GPU pool consume GPUs too and must be counted.

## Development

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements-dev.txt
pytest
```

The tests need no cluster. Rendering, status mapping, capacity, the HTTP contract and the reconciler are pure or use fakes. `K8sTrainingClient` is tested against mocked API objects. A kind-cluster integration test is a follow-up.

## Not in this service

- The `essedum-train` SDK, which runs inside the training image.
- The ICIP training API and admission scheduler.
- The Cloud executors (SageMaker, Vertex, Azure), which implement the same contract through their adapters.

# py-job-k8s-training-executer

Runs training as Kubernetes Jobs on GPU node pools (training contract v1). Modelled on `py-job-executer`
(Flask, Swagger at `/swagger`, `conf/conf.ini`) but **stateless**: ICIP is the source of truth, Kubernetes is runtime truth.

| Endpoint | Behaviour |
|---|---|
| `POST /training/runs` | Validates, creates per-run Secrets + Job, returns `{taskId}` (idempotent on resubmit) |
| `GET /training/runs/{taskId}/status` | `{state, podPhase, reason, exitCode, startedAt, finishedAt, failureClass}` |
| `POST /training/runs/{taskId}/stop` | Deletes Job, `propagationPolicy=Foreground` |
| `GET /training/runs/{taskId}/logs?follow&tail` | Chunked pod logs |
| `GET /capacity` | GPUs allocatable/used per pool and type |
| `GET /health` | Kubernetes API + object storage reachability |

Files: `jobspec.py` (validation, Job/Secret build), `status.py` (state mapping), `k8s_service.py` (API calls, capacity),
`reconciler.py` (60 s state push to ICIP), `deploy/k8s.yaml` (RBAC, PriorityClasses, Deployment, HPA 1-3).

Config: `conf/conf.ini`, overridable by env (`TRAINING_NAMESPACE`, `ICIP_BASE_URL`, `STORAGE_*`, `EXECUTOR_API_TOKEN`, ...).
Secrets only via env. Run: `python app.py`; tests: `python -m pytest tests`.

## Design decisions beyond the spec
- Exit 43 (evaluation gate) is reported `FAILED_PERMANENT` / reason `EvaluationGateFailed` (retrying cannot fix it).
- Failure details in `failureClass` (`OOM`, `EVICTED`, `NODE_LOST`, `ERROR`) match the template's `retryOn` values.
- Request may carry `callbackToken`; otherwise the executor generates one and returns it once in the create response.
- Params are stored in the per-run Secret (`ESSEDUM_PARAMS`), not in the Job spec. Secrets are owned by the Job.
- A stopped Job reports `CANCELLED` while terminating; afterwards status returns 404 (ICIP already knows it cancelled).
- Reconciler posts `EXECUTOR_STATE` events to `ICIP_BASE_URL` + `events_path`; the event type/endpoint are assumptions to agree with ICIP.
- Capacity is a TTL-cached list (15 s), not a watch-based informer; swap in a watch if API load matters.

# MTaaS — Python Executor Requirements (what Python must provide to ICIP)

> **Written for:** Python developers building `py-job-k8s-training-executer` (and the cloud adapters), plus the ICIP Java developers who call it.
>
> **Date:** 2026-12-08 · **Status:** Requirements / contract draft. Executor code now exists in `py-job-k8s-training-executer/` (committed in `d2fcba5f`), but it does not yet match the ICIP Java client. See §14 for the verified gaps (2026-12-11).
>
> **Sources:** `MTaaS-Training-Backend-Implementation.md` (§7, §16 — primary source for the call table), `MTaaS-BACKEND-IMPLEMENTATION.md` (§2, §4.7, §4.8 — event ingestion and the outbound task API). Where the two disagree, the conflict is listed in §2 and a recommendation is given. Nothing here is verified against a running service.

---

## 1. Role of the Python executor

The executor is a **thin, stateless adapter** between ICIP and Kubernetes (or a cloud training service).

**Python must:**

1. Accept training requests from ICIP and create the training job (K8s Job or cloud job).
2. Report facts about that job when ICIP asks (status, logs, capacity, health).
3. Stop jobs when ICIP asks.
4. Report job state back to ICIP when the job changes state and during periodic reconciliation.

**Python must not:**

- Store run state, retry decisions, quota or queue state. ICIP is the only writer of run state (MySQL `essedum_coredb`).
- Decide whether a run is retried, admitted or failed beyond translating exit codes into a `failureType` fact.
- Write to the ICIP database or to any training table.
- Log or return the callback token, the service token, or any `credential_ref`.

---

## 2. Conflicts to settle before coding

| # | Topic | Doc A (`MTaaS-BACKEND-IMPLEMENTATION.md`) | Doc B (`MTaaS-Training-Backend-Implementation.md`) | Recommendation |
|---|---|---|---|---|
| C1 | Base paths | `/api/v1/tasks`, `/api/v1/capacity` (said to come from `openapi.json`) | `/training/runs`, `/capacity` | **Use Doc B paths** (later document, complete table). Doc A's `openapi.json` is not in the repo. Confirm with ICIP. |
| C2 | Service auth header | `X-Service-Token` header | `Authorization: Bearer` (Keycloak client credentials, audience `essedum-training-executor`) | **Use Bearer JWT** and validate signature, `aud`, `exp`. |
| C3 | Status vocabulary | `TaskStatus` = Pending, Preparing, Running, Succeeded, Failed, Cancelled + separate `FailureType` | Flat states: PENDING, PREPARING, RUNNING, SUCCEEDED, FAILED_PERMANENT, FAILED_RETRYABLE, CANCELLED | **Use Doc A's split**: `state` (6 values) + `failureType` (6 values). Doc B's flat states fold into `failureType`. See §4.2. |
| C4 | Submit body | Doc A: `command`/`args`, `inputs[]`, `checkpointBaseUri`, `resumeFrom`, `namespace`, `nodeSelector`, `env`, `callback{url,token}` | Doc B: `entrypoint`, `params`, `inputUri`, `resumeUri`, `callbackUrl`, `callbackToken` | **Merged body in §4.1.** Confirm field names with ICIP. |
| C5 | Resource field names | Doc A: `gpu` | Doc B: `gpus` (and `gpuType`) | **Use `gpus`.** |
| C6 | Callback token scope | Per-run token, revoked when the run ends | Per-attempt token, revoked when the attempt ends | **Per-attempt** (Doc B). Python creates one K8s Secret per attempt. |
| C7 | Credential for executor reconcile reports | Not stated | Not stated | **Open** — see §6.3 (O-P2). |
| C8 | Gate-failure exit code 43 | Not mentioned | Exit 43 = evaluation gate failed (ICIP moves run to `NEEDS_REVIEW`) | **Add a `failureType` value** for it (see §4.2, O-P3). |
| C9 | Idempotent repeat submit | Repeat returns existing task with **200** | Repeat with same key returns existing `taskId`; duplicate-key case returns **409** with `taskId` in body | **Return 200 with existing task** on repeat. Return 409 only when the same key arrives with a different body. |

---

## 3. Endpoints Python must expose

Base URL: the executor service, e.g. `http://py-job-k8s-training-executer:5010` (Flask, port 5010, same style as `py-job-executer/app.py`).

| # | Method + path | Called by | Auth | Purpose |
|---|---|---|---|---|
| E1 | `POST /training/runs` | ICIP `ExecutorClient.submit` | Service JWT | Create the training job for one attempt (idempotent) |
| E2 | `GET /training/runs/{taskId}/status` | ICIP `ExecutorClient.status` (poller, reconciler) | Service JWT | Current state and facts of the job |
| E3 | `POST /training/runs/{taskId}/stop` | ICIP `ExecutorClient.stop` | Service JWT | Stop the job (idempotent) |
| E4 | `GET /training/runs/{taskId}/logs?tail&follow` | ICIP log proxy | Service JWT | Stream logs (text/plain, chunked) |
| E5 | `GET /capacity` | ICIP `ExecutorClient.capacity` (cached 30 s by ICIP) | Service JWT | GPU capacity per pool |
| E6 | `GET /health` | ICIP `ComputeTargetHealthJob` (every 5 min) | **None** (Kubernetes probes) | Liveness and dependency health |

Python also has **outbound** duties (not endpoints):

| # | Direction | Target | Purpose |
|---|---|---|---|
| O1 | Python → ICIP | `POST {callbackUrl}` (`/api/aip/training/internal/runs/{runId}/events`) | Report state changes and reconcile state (§6) |
| O2 | Pod SDK (`essedum-train`) → ICIP | Same endpoint, per-attempt token | Metrics, steps, checkpoints, evaluation (§6.2) |
| O3 | Python → Kubernetes API | Jobs, Pods, Secrets, Nodes | Create, read, delete (§5) |
| O4 | Python → storage (MinIO/S3, bucket `aiptest`) | Validate URIs and checkpoint prefixes (§7.3) | — |

---

## 4. Endpoint contracts (Java → Python → Java)

### 4.1 E1 — Create training job (`POST /training/runs`)

**Headers from Java**

| Header | Value | Notes |
|---|---|---|
| `Authorization` | `Bearer <service JWT>` | Required |
| `Idempotency-Key` | `<runId>:<attempt>` | Required. Same value for every retry of the same attempt. |
| `Content-Type` | `application/json` | — |

**Request body from Java** (`runId` = run UUID, `attempt` = integer ≥ 1)

```json
{
  "runId": "8f6c2a1e-0c4b-4d7e-9a7a-2f1b3c4d5e6f",
  "attempt": 2,
  "projectId": 42,
  "image": "essedum/train-hf:1.0",
  "entrypoint": "python -m essedum_train.run",
  "params": { "epochs": 3, "optimizer": "adam" },
  "resources": { "gpus": 1, "gpuType": "NVIDIA_A100", "cpu": "8", "memory": "32Gi" },
  "env": { "LOG_LEVEL": "INFO" },
  "namespace": "vibe-training",
  "nodeSelector": { "gpu-pool": "a100" },
  "inputUri": "s3://aiptest/42/datasets/imdb/v3/",
  "checkpointBaseUri": "s3://aiptest/42/8f6c2a1e-0c4b-4d7e-9a7a-2f1b3c4d5e6f/ckpt/",
  "resumeUri": "s3://aiptest/42/8f6c2a1e-0c4b-4d7e-9a7a-2f1b3c4d5e6f/ckpt/000012000/",
  "callbackUrl": "http://icip-service:8082/api/aip/training/internal/runs/8f6c2a1e-0c4b-4d7e-9a7a-2f1b3c4d5e6f/events",
  "callbackToken": "<per-attempt token, 256-bit, opaque>"
}
```

| Field | Required | Python rule |
|---|---|---|
| `runId`, `attempt`, `projectId` | yes | Used for labels and job name. `attempt` must match `Idempotency-Key`. |
| `image` | yes | Must match the allow-list in config (`IMAGE_ALLOWLIST_PREFIXES`). Reject otherwise with 422. |
| `entrypoint` | no | Passed to the container as command. If absent, use the image default. |
| `params` | yes | Passed to the pod as JSON in env `ESSEDUM_PARAMS`. Java already validates against the template schema; Python does not re-validate. |
| `resources.gpus` | yes (≥ 0) | `0` = CPU-only. Set `nvidia.com/gpu` limit only when `gpus > 0` and `CPU_ONLY` is false. |
| `resources.gpuType` | yes | Canonical `NVIDIA_A100` / `NVIDIA_H100` form (ICIP decision D6). Map to the node label from config. |
| `resources.cpu`, `resources.memory` | yes | K8s quantities (`"8"`, `"32Gi"`). Validate the format; 422 if invalid. |
| `namespace` | no | Default `TRAINING_NAMESPACE` (`vibe-training`). |
| `inputUri`, `checkpointBaseUri`, `resumeUri` | `resumeUri` optional | Must pass §7.3 URI checks. |
| `callbackUrl`, `callbackToken` | yes | Token goes into a per-attempt K8s Secret only (§5.2). Never logged or returned. |

**Response to Java — `202 Accepted` (new job) or `200 OK` (same key, job already exists)**

```json
{
  "taskId": "tr-8f6c2a1e-2",
  "runId": "8f6c2a1e-0c4b-4d7e-9a7a-2f1b3c4d5e6f",
  "attempt": 2,
  "state": "PENDING",
  "failureType": null,
  "message": null,
  "createdAt": "2026-12-08T09:12:03Z",
  "startedAt": null,
  "finishedAt": null
}
```

| Field | Required by Java? | Rule |
|---|---|---|
| `taskId` | **Yes — the only field Java must persist** (`run_attempt.executor_task_id`) | Deterministic from `runId` + `attempt` (e.g. `tr-<first 8 hex of runId>-<attempt>`). ≤ 128 chars, valid K8s name. Same value on every repeat. |
| `state`, `failureType`, `message` | Recommended | Lets Java record `Pending` (Unschedulable) on the attempt. |
| timestamps | Optional | ISO-8601 UTC. |

**Java's handling of the response** (from Doc B §7.2): `2xx` → use `taskId`. Java treats 200 and 202 the same.

**Error responses**

| Status | When | Java does |
|---|---|---|
| 400 | Malformed JSON or missing required field | Run → FAILED (permanent) |
| 401 | Missing/invalid service JWT | Alert; counts against breaker |
| 409 | Same `Idempotency-Key` with a **different** body | Reads `taskId` from body if present, else reconciles |
| 422 | Image not allowed, bad resource quantity, unsafe URI | Run → FAILED (permanent), `detail` kept (truncate 1 KB) |
| 429 | Too many concurrent submits | Transient: retry, breaker |
| 503 | Kubernetes API unavailable | Transient: run → QUEUED, breaker |

**Timing:** Java's read timeout is **15 s** and it retries 2× with jitter. Return within a few seconds: create the Job and return. Do **not** wait for the pod to start.

---

### 4.2 E2 — Job status (`GET /training/runs/{taskId}/status`)

**Response to Java — `200 OK`**

```json
{
  "taskId": "tr-8f6c2a1e-2",
  "state": "FAILED",
  "failureType": "OOM",
  "podPhase": "Failed",
  "reason": "OOMKilled",
  "exitCode": 137,
  "message": "container trainer exceeded memory limit",
  "startedAt": "2026-12-08T09:13:10Z",
  "finishedAt": "2026-12-08T10:02:44Z"
}
```

**`state`** (exactly one of): `PENDING | PREPARING | RUNNING | SUCCEEDED | FAILED | CANCELLED`

**`failureType`** (set only when `state` = `FAILED` or `CANCELLED`, else `null`): `FAILED_RETRYABLE | FAILED_PERMANENT | OOM | EVICTED | NODE_LOST | CANCELLED | EVAL_GATE_FAILED`

`EVAL_GATE_FAILED` is proposed (O-P3). It is needed because exit 43 must reach ICIP as a distinct fact.

**Mapping rules (Python translates facts; ICIP decides the run state):**

| Kubernetes / container fact | `state` | `failureType` |
|---|---|---|
| Pod unschedulable (no GPU / node selector mismatch) | `PENDING` | `null`; `reason = "Unschedulable"` |
| Init containers running | `PREPARING` | `null` |
| Trainer container running | `RUNNING` | `null` |
| Exit 0 | `SUCCEEDED` | `null` |
| Exit 42 (SDK: permanent error) | `FAILED` | `FAILED_PERMANENT` |
| Exit 43 (SDK: evaluation gate failed) | `FAILED` | `EVAL_GATE_FAILED` |
| Container `OOMKilled` (reason, exit 137) | `FAILED` | `OOM` |
| Pod `Evicted` | `FAILED` | `EVICTED` |
| Node `NotReady` / node lost | `FAILED` | `NODE_LOST` |
| Any other non-zero exit | `FAILED` | `FAILED_RETRYABLE` (proposed default — confirm) |
| Stop requested and job terminated | `CANCELLED` | `CANCELLED` |

**Java handling:** `404` → Java reconciles (treats as `FAILED_RETRYABLE` if the run is still ADMITTED/RUNNING). Any other `5xx`/timeout → Java keeps the current state and polls again later (read 5 s, retry 2×).

**Status must be derivable from the cluster alone.** Python keeps no database. If the job object is gone, return `404`.

---

### 4.3 E3 — Stop (`POST /training/runs/{taskId}/stop`)

**Request:** no body (optional `{"reason": "USER_STOP"}` for logging).

**Response — `202 Accepted`**

```json
{ "taskId": "tr-8f6c2a1e-2", "state": "CANCELLED" }
```

**Rules**

- Idempotent. Stopping a job that is already terminal returns `202` with its current state.
- Delete or suspend the Job (propagate `Foreground`/`Background` so the pod terminates). Keep the Job object until ICIP has seen a terminal status, or report the terminal state in the response.
- `404` is valid: Java treats it as success ("already gone"). Do not return 404 for an existing-but-finished job.

Java: read 10 s, retry 3× (safe because stop is idempotent).

---

### 4.4 E4 — Logs (`GET /training/runs/{taskId}/logs?tail=200&follow=true`)

- Response: `200`, `Content-Type: text/plain; charset=utf-8`, **chunked** transfer.
- `tail` = number of lines from the end (default 200, max 5000). `follow=true` keeps the stream open until the container finishes, then closes it.
- Pod not yet created or still `PENDING`: `200` with an empty body (not an error).
- Unknown `taskId`: `404`.
- Python does **not** store logs. ICIP proxies them.
- Optional `container=` query for the init container name.

Java: read 30 s, no retry (streaming).

---

### 4.5 E5 — Capacity (`GET /capacity`)

**Response — `200 OK`**

```json
{
  "pools": [
    { "gpuType": "NVIDIA_A100", "allocatable": 8, "inUse": 3 },
    { "gpuType": "NVIDIA_H100", "allocatable": 2, "inUse": 2 }
  ],
  "freeGpus": 4,
  "generatedAt": "2026-12-08T09:12:00Z"
}
```

- `allocatable` = sum of `nvidia.com/gpu` allocatable on Ready nodes that match `GPU_POOL_LABEL`.
- `inUse` = sum of `nvidia.com/gpu` requests of **non-terminal** pods in the training namespace (and other namespaces that share the pool).
- `freeGpus` = Σ(allocatable − inUse). **Proposed**: Python returns this total so Java does not compute it (Java's doc says it derives `freeGpus` from pools; confirm).
- Map node GPU product labels (e.g. `NVIDIA-A100-SXM4-80GB`) to canonical `NVIDIA_A100`. Unknown products are reported under their raw label, not dropped.
- Served from an informer cache inside Python, not a live list on each call. Java caches the result 30 s anyway.

Java: read 3 s.

---

### 4.6 E6 — Health (`GET /health`)

- **No authentication** (used by Kubernetes probes).
- `200` when healthy, `503` when not.

```json
{ "status": "UP", "k8s": "ok", "storage": "ok", "version": "1.0.0" }
```

- `k8s`: a cheap API call succeeds. `storage`: a HEAD on the bucket succeeds. Values `ok | error`.
- Java sets the target `HEALTHY`/`DEGRADED`/`UNREACHABLE` from this and from E5.

Java: read 3 s, every 5 min.

---

## 5. Kubernetes Job requirements (for E1)

### 5.1 Job object

| Item | Requirement |
|---|---|
| Name | `tr-<runId first 8 hex>-<attempt>` (from `taskId`). |
| Namespace | `namespace` from request, else `TRAINING_NAMESPACE`. |
| Labels | `essedum/run=<runId>`, `essedum/attempt=<n>`, `essedum/project=<projectId>`, `essedum/managed-by=executor`. The reconciler lists Jobs by `essedum/run`. |
| `backoffLimit` | **`0`**. Retries belong to ICIP, not Kubernetes. Otherwise a retry can run twice without ICIP knowing. |
| `restartPolicy` | `Never` |
| `activeDeadlineSeconds` | `MAX_JOB_SECONDS` (default 86400) |
| `ttlSecondsAfterFinished` | Long enough for ICIP to poll the final state (e.g. 24 h). Do not let K8s delete the Job before ICIP has seen the terminal state. |
| `priorityClassName` | From config (design has PriorityClasses) |
| `nodeSelector`, `tolerations` | From request `nodeSelector` plus config `GPU_POOL_LABEL`. |
| GPU | `resources.limits["nvidia.com/gpu"] = gpus` when `gpus > 0` and `CPU_ONLY=false`. Omit when `CPU_ONLY=true`. |
| Security | Non-root user, `allowPrivilegeEscalation: false`, no `hostPath`, no privileged containers. |
| Init | Optional init container for data/checkpoint prep. Its state feeds `PREPARING`. |

### 5.2 Per-attempt Secret

- One Secret per attempt, e.g. `tr-<runId8>-<attempt>-cb`, in the same namespace.
- Holds `callbackToken`, mounted as env `ESSEDUM_CALLBACK_TOKEN` (or as a file). Also holds nothing else secret.
- Delete the Secret when the Job is deleted (`ownerReferences` to the Job is the simplest way).

### 5.3 Environment passed to the pod

| Env var | Source |
|---|---|
| `ESSEDUM_RUN_ID` | `runId` |
| `ESSEDUM_ATTEMPT` | `attempt` |
| `ESSEDUM_PROJECT_ID` | `projectId` |
| `ESSEDUM_PARAMS` | `params` as JSON string |
| `ESSEDUM_INPUT_URI` | `inputUri` |
| `ESSEDUM_CHECKPOINT_BASE_URI` | `checkpointBaseUri` |
| `ESSEDUM_RESUME_FROM` | `resumeUri`, **only when set** (SDK restores model, optimizer, RNG) |
| `ESSEDUM_CALLBACK_URL` | `callbackUrl` |
| `ESSEDUM_CALLBACK_TOKEN` | from the Secret (§5.2) |
| `ESSEDUM_CPU_ONLY` | config |
| request `env` | merged; must not override `ESSEDUM_*` keys (reject with 422) |

### 5.4 Exit codes (contract with the `essedum-train` SDK)

| Exit code | Meaning | Facts reported (§4.2) |
|---|---|---|
| 0 | Success | `SUCCEEDED` |
| 42 | Permanent failure, do not retry | `FAILED` / `FAILED_PERMANENT` |
| 43 | Evaluation gate failed | `FAILED` / `EVAL_GATE_FAILED` (ICIP → `NEEDS_REVIEW`) |
| 137 + `OOMKilled` | Out of memory | `FAILED` / `OOM` |
| other | Retryable failure | `FAILED` / `FAILED_RETRYABLE` |

---

## 6. Python → ICIP reporting (outbound callbacks)

### 6.1 Endpoint and auth

- `POST {callbackUrl}` — i.e. `POST /api/aip/training/internal/runs/{runId}/events`.
- Header: `Authorization: Bearer <callbackToken>` (the per-attempt token from the Secret).
- ICIP rejects the call if the token is wrong, revoked, or belongs to another attempt. This endpoint is **not** reachable through the browser gateway route.

### 6.2 Event envelope

```json
{
  "type": "CHECKPOINT_SAVED",
  "runId": "8f6c2a1e-0c4b-4d7e-9a7a-2f1b3c4d5e6f",
  "attempt": 2,
  "ts": "2026-12-08T09:12:03Z",
  "idempotencyKey": "8f6c2a1e-0c4b-4d7e-9a7a-2f1b3c4d5e6f:2:ckpt:12000",
  "payload": {
    "step": 12000,
    "uri": "s3://aiptest/42/8f6c2a1e-0c4b-4d7e-9a7a-2f1b3c4d5e6f/ckpt/000012000/",
    "manifestSha256": "9b1e…",
    "metrics": { "loss": 0.412 }
  }
}
```

**Event types**

| `type` | Sent by | `payload` (proposed unless marked) |
|---|---|---|
| `STATE_CHANGED` | Executor (state reports, §6.4) and SDK (`TRAINER_FINISHED`) | `{ "state", "failureType", "exitCode", "reason", "source": "EXECUTOR" \| "SDK" }` |
| `METRIC` | SDK | `{ "points": [ { "name", "step", "value", "ts" } ] }` — **max 500 points per event** |
| `STEP_STARTED` / `STEP_FINISHED` | SDK | `{ "step": "<name>", "outputUri"?, "cacheKey"? }` |
| `CHECKPOINT_SAVED` | SDK | `{ "step", "uri", "manifestSha256", "metrics" }` (from the example in Doc A §2.2) |
| `EVALUATION` | SDK | `{ "gates": [ { "name", "value", "threshold", "passed" } ], "passed" }` |
| `LINEAGE` | SDK | Phase 7, not needed for the UI |

### 6.3 idempotencyKey (required)

- Format: `<runId>:<attempt>:<kind>:<discriminator>`.
- Examples: `…:2:ckpt:12000`, `…:2:metric:12000-12499`, `…:2:state:FAILED`, `…:2:trainer-finished`.
- **Must be deterministic**: the same event produces the same key on every retry, so ICIP can dedupe (unique index on `(run_id, idempotency_key)`).

### 6.4 Delivery rules

- Retry with exponential backoff and jitter.
- When ICIP is unreachable, **spool to local disk** and replay in order on reconnect (Doc A §2.2 — the SDK spools; the executor sends small state reports and retries in memory).
- ICIP responses Python must handle:

| ICIP response | Python action |
|---|---|
| `2xx` (including a duplicate, ICIP returns 2xx) | Done |
| `409` / `200` with `ignored: true` (run already terminal) | Done. Do not retry. |
| `401` / `403` | Token revoked or wrong: stop sending, log once (no token in log), drop the spool for that attempt |
| `400` | Bad envelope: log, drop that event, continue |
| `5xx` / timeout | Retry with backoff |

### 6.5 Executor state reports and reconciliation

- On start-up and every **60 s**, Python lists Jobs with label `essedum/run` and posts each job's current state (`STATE_CHANGED`, `source: "EXECUTOR"`) to ICIP.
- ICIP treats these as **facts**. It never moves a terminal run backwards, and it deletes Jobs it no longer considers active. Python must then delete the Job when ICIP asks (via E3) or after a long TTL.
- **Open (O-P2):** the executor has no per-attempt token except inside each Secret. Options: (a) executor reads each Secret's callback token; (b) a separate `POST /api/aip/training/internal/executor/{targetId}/state-report` authenticated by the **service JWT**. **Recommend (b)** — it keeps the executor from reading every run's tokens.

---

## 7. Security

### 7.1 Inbound auth (ICIP → Python)

- Every endpoint except `GET /health` requires `Authorization: Bearer <JWT>`.
- Validate: signature (JWKS from Keycloak), `aud = essedum-training-executor`, `exp`, `iss`.
- Return `401` without leaking why.
- Never log the token.

### 7.2 Secrets

- Compute-target credentials are referenced by `credential_ref` and read from the platform secret store at call time. They are not in ICIP's DB or in the Python config file.
- Callback tokens: only in the per-attempt Secret and the pod env. Never in logs, error bodies or the Job spec's annotations.
- `conf/conf.ini` must not contain tokens. Use env vars.

### 7.3 URI and image checks

- `inputUri`, `checkpointBaseUri`, `resumeUri` must be `s3://` URIs inside `STORAGE_BUCKET` and under the project prefix `<projectId>/`. Reject anything else with `422`. This stops arbitrary read/write to other buckets.
- `resumeUri` must point to an existing object prefix (HEAD the manifest). Missing → `422`.
- `image` must match `IMAGE_ALLOWLIST_PREFIXES`.

### 7.4 Input validation

- Validate every field's type and length. Validate K8s quantity format for `cpu` and `memory`.
- Do not build K8s objects by string concatenation of user values; use the Kubernetes client's object model.

---

## 8. Error format

**Recommended** (Doc A D2 = RFC 7807 everywhere, with `code` and `retryable` as extension members):

```json
{
  "type": "about:blank",
  "title": "Image not allowed",
  "status": 422,
  "detail": "image 'docker.io/x/y:latest' is not in IMAGE_ALLOWLIST_PREFIXES",
  "code": "IMAGE_NOT_ALLOWED",
  "retryable": false
}
```

- `code` values used by ICIP for branching: `INVALID_REQUEST`, `UNAUTHORIZED`, `IMAGE_NOT_ALLOWED`, `INVALID_RESOURCES`, `UNSAFE_URI`, `TASK_NOT_FOUND`, `IDEMPOTENCY_CONFLICT`, `K8S_UNAVAILABLE`, `RATE_LIMITED`.
- `retryable: true` only for 429, 503, and transient K8s errors.
- Truncate `detail` to 1 KB (ICIP truncates too).

---

## 9. Non-functional requirements

| Item | Requirement |
|---|---|
| Statelessness | No database, no local state needed to answer E1–E6. Restart-safe. |
| Response time | E1 returns within ~5 s (Java read timeout 15 s). E2 within ~2 s (5 s). E3 within ~5 s (10 s). |
| Cache | Capacity from an informer (not per-request list). Java caches 30 s. |
| Concurrency | Idempotent endpoints must be safe to run on several replicas. Job creation uses the deterministic name, so a second create returns 409 from K8s → return the existing task (200). |
| Logging | Structured JSON. Fields: `runId`, `attempt`, `taskId`, `op`, `outcome`. Never tokens or `credential_ref`. |
| Metrics | `training_executor_requests_total{op,outcome}`, `training_executor_latency_seconds{op}`, `training_executor_jobs{state}`. |
| Config | Env vars (see §10). `conf/conf.ini` holds non-secret defaults only. |
| API docs | Swagger/OpenAPI generated from the Flask app (like `py-job-executer`). This spec is also the source for ICIP's WireMock stubs. |

---

## 10. Configuration (environment variables)

| Variable | Default | Purpose |
|---|---|---|
| `TRAINING_NAMESPACE` | `vibe-training` | Default namespace |
| `GPU_POOL_LABEL` | — | Node label selecting the GPU pool |
| `CPU_ONLY` | `false` | Drop GPU limits (laptops, no GPU) |
| `MAX_JOB_SECONDS` | `86400` | `activeDeadlineSeconds` |
| `STORAGE_ENDPOINT`, `STORAGE_BUCKET` | — | MinIO/S3 (bucket `aiptest`) |
| `IMAGE_ALLOWLIST_PREFIXES` | — | Comma-separated allowed image prefixes |
| `PRIORITY_CLASS_NAME` | — | K8s PriorityClass for training pods |
| `JWT_JWKS_URL`, `JWT_AUDIENCE` | — | Service-token validation (`JWT_AUDIENCE=essedum-training-executor`) |
| `ICIP_CALLBACK_ALLOWED_HOSTS` | — | Hosts Python may send callbacks to (SSRF guard) |
| `SPOOL_DIR` | `/var/spool/essedum-train` | Local spool for undelivered callbacks |

---

## 11. Cloud adapters (SageMaker, Vertex AI, Azure ML)

- Implement the **same** E1–E6 paths and the same response shapes, so ICIP's `CloudExecutorClient` can reuse them (phase 6+).
- Delegate to the existing `/api/service/v1/pipelines/training/*` code in `py-job-sagemaker-executer/`, `py-job-vertex-executer/`, `py-job-azure-executer/`.
- Map each provider's job states to the same `state` and `failureType` vocabulary (§4.2).
- Provider job ids become `taskId` (must still be ≤ 128 chars).

---

## 12. Acceptance checklist

Python is ready for ICIP integration when all of these pass:

- [ ] E1 twice with the same `Idempotency-Key` → one Job, same `taskId`, second response `200`.
- [ ] E1 with the same key and a different body → `409`.
- [ ] E1 with an image outside the allow-list → `422`, no Job created.
- [ ] E1 with `resumeUri` outside `<projectId>/` → `422`.
- [ ] Job has `backoffLimit: 0`, labels `essedum/run` and `essedum/attempt`, and `activeDeadlineSeconds`.
- [ ] Callback token is in the Secret only: not in the Job spec, logs, or API responses (grep the logs).
- [ ] E2 for a pod that OOMs → `FAILED` / `OOM`; exit 42 → `FAILED_PERMANENT`; exit 43 → `EVAL_GATE_FAILED`; exit 0 → `SUCCEEDED`.
- [ ] E2 after the Job is deleted → `404`.
- [ ] E3 twice → both `202`; stop on a finished job → `202` with its terminal state.
- [ ] E4 with `follow=true` closes when the container exits; pending pod → empty `200`.
- [ ] E5 `freeGpus` = Σ(allocatable − inUse) and GPU product labels are mapped to canonical names.
- [ ] E6 returns `503` when K8s is down and `200` otherwise, without auth.
- [ ] Every call without a valid JWT (except E6) → `401`.
- [ ] Callbacks: a replayed event is accepted, and a callback sent after the run is terminal is ignored, not retried.
- [ ] Executor restart: reconcile report is posted for every `essedum/run` Job within 60 s.
- [ ] Contract test: the OpenAPI document generated from the Flask app matches §4 (use it as the WireMock stub source for ICIP).

---

## 13. Open questions for the Python team

| ID | Question | Recommendation | Needed for |
|---|---|---|---|
| O-P1 | Final base path: `/training/runs` (Doc B) or `/api/v1/tasks` (Doc A + `openapi.json`) | `/training/runs`; publish the OpenAPI file with the executor | E1–E4 |
| O-P2 | Which credential the executor uses for reconcile state reports (§6.5) | Service JWT on a dedicated internal state-report endpoint | §6.5 |
| O-P3 | Add `EVAL_GATE_FAILED` to `failureType`, or report exit 43 as `FAILED_PERMANENT` | Add `EVAL_GATE_FAILED` | E2 |
| O-P4 | Unknown non-zero exit codes | `FAILED_RETRYABLE` | E2 |
| O-P5 | `freeGpus` returned by Python or computed by Java from `pools` | Python returns it | E5 |
| O-P6 | Auth header: `Bearer` JWT (Doc B) or `X-Service-Token` (Doc A) | `Bearer` JWT | §7.1 |
| O-P7 | `gpus` vs `gpu` field name | `gpus` | E1 |
| O-P8 | Are `STATE_CHANGED` executor reports and SDK facts on the same endpoint and token? | Same endpoint; executor uses the service-JWT endpoint from O-P2 | §6 |

**Not in this document (other teams):**

- Monitoring/deployment socket and `deploymentId` (`builder-service`, decision D1 in Doc B). Not implemented by the executor.
- ICIP Java classes (`ExecutorClient`, state machine, admission). Those are described in the two MTaaS documents.

---

## 14. Alignment status (2026-12-11)

Java (`sv/icip-service/src/main/java/com/lfn/icip/training/`) and Python (`py-job-k8s-training-executer/`) were aligned to
this document and to the MTaaS design. The training package compiles with JDK 21 against the local Maven jars (76 files,
Lombok enabled; `javac` only, no Maven build). The Python tests were updated but **not run**: `pytest`, Flask and the
Kubernetes client are not installed here, and the package index is unreachable.

| # | Earlier gap | Resolution | Where |
|---|---|---|---|
| V1 | Paths: Java `/api/v1/tasks`, Python `/training/runs` | Java uses `/training/runs`, `/training/runs/{id}/status`, `/stop`, `/logs`, `/capacity`, `/health` | `K8sGpuExecutorClient.java`, `app.py` |
| V2 | Auth: Java `X-Service-Token`, Python static Bearer that failed open when unset | Java sends `Authorization: Bearer` (except `/health`). Python fails closed (503 if the token is unset, 401 on mismatch) | `K8sGpuExecutorClient.java`, `app.py` `auth()` |
| V3 | Submit body differed (`callback{}`, `command`, `gpus` vs `gpu`, `gpuPool`) | One body for both sides: `runId`, `attempt`, `projectId`, `image`, `entrypoint[]`, `params`, `resources{gpus,...}`, `nodeSelector`, `priority`, `dataset`, `inputUri`, `outputUri`, `resumeCheckpointUri`, `callbackUrl`, `callbackToken` | `ExecutorDtos.java`, `jobspec.validate()`, `AdmissionScheduler.buildRequest()` |
| V4 | Executor generated and returned the callback token | ICIP generates it and stores the hash. The executor requires it and never returns it | `AdmissionScheduler.reserve()`, `jobspec.validate()` |
| V5 | Status vocabulary mismatch; unknown states mapped to PENDING | Java reads `state` / `failureClass` / `reason`. `FAILED_RETRYABLE` and `FAILED_PERMANENT` both map to FAILED; exit 43 (`EvaluationGateFailed`) moves the run to `NEEDS_REVIEW` | `RunLifecycleService.applyExecutorStatus()`, `TaskState.fromExecutor()` |
| V6 | Capacity shape mismatch | Python returns `totalGpus`, `freeGpus` and `pools[]`; Java reads the totals | `k8s_service.capacity()`, `ExecutorDtos.Capacity` |
| V7 | Executor pushed `EXECUTOR_STATE` events that ICIP rejected | Removed: the executor no longer calls ICIP (`reconciler.py` deleted). `RunStatusPoller` (10 s) and `ReconcilerJob` (60 s, for stale runs) read state through `GET .../status` | `RunStatusPoller.java`, `ReconcilerJob.java` |
| V8 | This header said no code existed | Updated | This file |
| V9 | Port 5000 in the executor, 5010 in ICIP and the design | 5010 everywhere (`conf.ini`, `config.py`, `Dockerfile`, `deploy/k8s.yaml`) | |
| V10 | A 4xx from the executor left the run ADMITTED with no task id (it would stall) | The run goes to FAILED with `EXECUTOR_REJECTED`. A 5xx or unreachable executor still reverts to QUEUED | `AdmissionScheduler.failRejected()` |
| V11 | Null optional fields from Java became the text `"None"` in the pod env | Normalised to `""` | `jobspec.validate()` |
| V12 | Entrypoint sent as a single string | The template string is split on whitespace into an argv list | `AdmissionScheduler.buildRequest()` |

### Still open (not implemented, or a conflict with the design)

| # | Item | Why it is open |
|---|---|---|
| S1 | **Auth is a shared Bearer secret, not the Keycloak service JWT** the design requires (audience `essedum-training-executor`) | Needs a client-credentials token in ICIP and JWKS validation in Python. Both sides currently use one shared value (`TRAINING_EXECUTOR_SERVICE_TOKEN` in ICIP, `EXECUTOR_API_TOKEN` in the executor). They must be equal. |
| S2 | **The trainer container receives the platform storage keys** (`AWS_ACCESS_KEY_ID` and secret, from `*-storage`). The design says user code never sees platform credentials, but the SDK writes checkpoints to S3 directly, so it needs some storage access | Design conflict. Options: per-run, prefix-scoped STS credentials, or a checkpoint upload sidecar. Needs a decision. |
| S3 | **`inputUri` is always empty.** ICIP sends only `dataset{id, version}`, and nothing maps a dataset to a URI | Dataset URI resolution is owned by the dataset service (design open question O2). The pod receives `ESSEDUM_DATASET_ID` and `ESSEDUM_DATASET_VERSION`. |
| S4 | **Orphan Job deletion** | Done (2026-12-11). `ReconcilerJob.sweepOrphans()` (every 5 min) lists the executor's Jobs (`GET /training/runs`) and deletes any whose run is no longer ADMITTED/RUNNING on the same attempt. Jobs younger than 2 minutes are skipped. |
| S5 | **SDK callback header** `X-Run-Token` | Done (2026-12-11). `essedum-train/` sends the token from `ESSEDUM_CALLBACK_TOKEN` as `X-Run-Token`. Tests: `python -m unittest discover -s essedum-train/tests`. |
| S6 | **Model registry** (`PromotionService` → `ModelRegistryGateway`) | Still the stub. Target decided in `MTaaS-BACKEND-IMPLEMENTATION.md` §10 item 2. |
| S7 | Cloud executors (SageMaker, Vertex, Azure) do not have the `/training/*` contract | Design phase 6. |
| S8 | Python tests not run in this environment | Run `python -m pytest tests` in `py-job-k8s-training-executer/` with Flask, kubernetes and pytest installed. |
| S9 | **Entrypoint must name the function.** The executor's default entrypoint is `python -m essedum_train.run` with no argument, which exits 42. Every template must set `module:function`, for example `python -m essedum_train.run mytrain:train`. | Template configuration |

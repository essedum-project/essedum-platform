# Essedum MTaaS — Training Orchestration Backend (ICIP) — Implementation Guide

> **Scope of this document.** This is an **implementation plan / overview** for the **Java (Spring Boot) backend** of Model Training as a Service (MTaaS) inside the existing **ICIP service**. It intentionally does **not** contain full Java class bodies — only the steps, contracts, package layout, and the decisions that must be made. The **database** part is documented separately (Section 6) and includes the **scripts** (Liquibase changesets + raw SQL).
>
> Frontend (Angular) mock screens are handled in other branches and are **out of scope** here. This guide is the backend contract those screens will consume.
>
> Source material: the MTaaS technical design, the `API FOR MONITORING` sample file, and the Python executor `openapi.json` (training contract v1).

---

## 1. What we are building (one paragraph)

MTaaS adds a **training layer inside ICIP** plus one **new stateless Python executor**. The UI talks **only** to ICIP. ICIP owns run state, GPU quotas, queueing, metrics, checkpoints and lineage; the executor only turns a request into a Kubernetes Job and reports facts back. Every state change happens in ICIP through a single state machine; executors and the SDK report facts, ICIP decides the state.

```
UI ──► API Gateway ──► ICIP (Java) ──► Python K8s GPU executor ──► K8s Job (GPU pod)
                          ▲                     │
                          │  events (metrics / checkpoints / steps / lineage)
                          └───────────  essedum-train SDK inside the pod
```

- **ICIP** = orchestrator / source of truth (Java, Spring Boot, port **8082**, root package `com.lfn.icip`).
- **Python executor** = `py-job-k8s-training-executer` (Flask, port **5010**), contract v1 from `openapi.json`.
- **Database** = MySQL `essedum_coredb` (ICIP owns all training state; executors keep none).
- **Object storage** = MinIO/S3 bucket `aiptest` (already configured as `icip.container.minio.bucket`), one prefix per project/run for checkpoints and step outputs.

---

## 2. The single most important thing: how Java connects to Python

There are **two directions**. Both must be implemented and both are tested independently.

### 2.1 Outbound — ICIP → Python executor (ICIP drives)

ICIP already talks to Python services the same way today: `ICIPPipelineService` uses a `RestTemplate` built from `RestTemplateBuilder` against `icip.container.pyjob.url` (default `http://py-job-executer:5000`). **Reuse this pattern** for training.

- Introduce an **`ExecutorClient`** interface with a `K8sGpuExecutorClient` implementation (later `CloudExecutorClient` for SageMaker/Vertex/AzureML adapters). Build it on **`WebClient`** (`spring-boot-starter-webflux` is already a dependency) with per-call **timeouts, bounded retry and a circuit breaker per compute target**. If a plain client is preferred for the first cut, `RestTemplate` is acceptable — but keep it behind the interface so it can be swapped.
- The base URL comes from **`compute_target.executor_url`** (fall back to a config default, e.g. `icip.container.training.executor.url` → `http://py-job-k8s-training-executer:5010`).
- **Every outbound call sends the ICIP service token in the `X-Service-Token` header** (client-credentials token; see Section 5.3). The executor rejects anything else.
- **Follow `openapi.json` — these are the real paths** (the design narrative's `/training/runs*` names are illustrative only):

| Purpose | Method + path (contract v1) | ICIP caller |
|---|---|---|
| Create training task (creates the K8s Job) | `POST /api/v1/tasks` | admission / submit |
| Task status | `GET /api/v1/tasks/{taskId}` | status poller, reconciler |
| Stop task | `POST /api/v1/tasks/{taskId}/stop` | stop/resume |
| Task logs (tail/follow) | `GET /api/v1/tasks/{taskId}/logs?tail&follow` | log proxy |
| GPU capacity | `GET /api/v1/capacity` | admission, health job |
| Health | `GET /health` | health job (unauthenticated) |

- **Request mapping** — ICIP builds `CreateTaskRequest` from the `training_run` row + current attempt:
  `runId` (run UUID), `projectId`, `attempt`, `image`, `command`/`args`, `env` (including `ESSEDUM_RESUME_FROM`, callback URL/token), `params` (template params), `resources` (`cpu`, `memory`, `gpu`, `gpuType`), `namespace` (`icip.container.namespace.training` = `vibe-training` by default), `nodeSelector`, `inputs[]`, `checkpointBaseUri`, `resumeFrom`, and `callback{ url, token }`.
- **Response mapping** — `TaskResponse{ taskId, runId, attempt, status, failureType, message, createdAt, startedAt, finishedAt }`. Persist `taskId` on the `run_attempt` row (`executor_task_id`). The call is **idempotent per `(runId, attempt)`** — a repeat returns the existing task with 200; treat 200 and 202 the same on the ICIP side.
- **Status vocabulary from the executor** is `TaskStatus` = `Pending | Preparing | Running | Succeeded | Failed | Cancelled`, and `FailureType` = `FAILED_RETRYABLE | FAILED_PERMANENT | OOM | EVICTED | NODE_LOST | CANCELLED`. ICIP translates these into its own run states (Section 4.4) — it never stores the executor's words verbatim as its own state.

### 2.2 Inbound — Python executor / SDK → ICIP (executor reports)

- The pod posts events to **`POST /api/aip/training/internal/runs/{runId}/events`**.
- Authenticated by a **per-run token** (random 256-bit, stored **hashed** in ICIP, delivered to the pod as a Kubernetes Secret, **revoked when the attempt ends**). Not the service token.
- **Event envelope** (SDK → ICIP):

```json
{
  "type": "CHECKPOINT_SAVED",
  "runId": "8f6c...",
  "attempt": 2,
  "ts": "2026-11-16T09:12:03Z",
  "idempotencyKey": "8f6c...:2:ckpt:12000",
  "payload": { "step": 12000, "uri": "s3://aiptest/42/8f6c.../ckpt/000012000/",
               "manifestSha256": "9b1e...", "metrics": { "loss": 0.412 } }
}
```

- Event types to ingest: `STATE_CHANGED`, `METRIC`, `STEP_STARTED`, `STEP_FINISHED`, `CHECKPOINT_SAVED`, `EVALUATION`, `LINEAGE`.
- **`idempotencyKey` makes replays safe** — the SDK retries with backoff and spools to disk when ICIP is unreachable, so ICIP must dedupe on it.
- The executor also **reconciles**: on startup and every 60 s it lists Jobs labelled `essedum/run` and posts their state; ICIP deletes Jobs it no longer considers active. So ICIP's internal endpoint must tolerate a "state report" for a run that is already terminal (ignore, do not regress).

### 2.3 Internal-only access

- `/api/aip/training/internal/**` must be reachable **only** by the executor/SDK (service token or per-run token), never by end users. Enforce it at ICIP (method security) **and** ensure the gateway does not expose it to the browser (Section 7.1).
- `GET /health` on the executor stays unauthenticated (Kubernetes probes).

### 2.4 Contract notes / discrepancies to settle up front

1. **Path names.** Use the `openapi.json` paths (`/api/v1/tasks*`), not the design narrative's `/training/runs*`.
2. **`deploymentId` vs `runId`.** The monitoring sample uses `deploymentId` (`dep-7f3a2c`). Decide now: treat **`deploymentId` == the run UUID** and expose a thin `deployments/**` facade over the run aggregate (recommended), rather than inventing a second identity.
3. **State vocabulary.** The monitoring sample shows `RUNNING / COMPLETED / STOPPING / DEPLOYING / REGISTERING`; the internal machine uses `QUEUED / ADMITTED / RUNNING / RETRYING / SUCCEEDED / FAILED / CANCELLED / NEEDS_REVIEW`. Keep the internal machine authoritative and project a **read model** for the FE (Section 4.13).
4. **`pipeline_status` + `deploymentId`.** The existing builder-service socket must additionally carry `deploymentId` so the FE can call the monitoring APIs — that is a Python/other-branch change; note it, do not implement it here.

---

## 3. Package layout (Java)

Add a new `training` package under the ICIP root package, mirroring the existing `mlops` package conventions (controller / service / repository / dto / exception).

```
sv/icip-service/src/main/java/com/lfn/icip/training/
├── config/          TrainingConfig, TrainingProperties, ExecutorWebClientConfig
├── model/           JPA entities: TrainingRun, TrainingTemplate, ComputeTarget, GpuQuota,
│                    RunAttempt, RunStep, RunCheckpoint, RunMetric, StepCache,
│                    LineageNode, LineageEdge, TrainingRunEvent, IdempotencyRecord
├── model/enums/     RunState, TaskState, FailureType, Framework, TargetType, StepState,
│                    LineageKind, LineageRelation, RegistrationState
├── repository/      Spring Data JPA repositories (one per aggregate root)
├── dto/             request/response DTOs (submit, run detail, template, quota, queue,
│                    monitoring projections, event envelope)
├── state/           RunStateMachine (+ allowed-transition table)
├── admission/       AdmissionScheduler, QuotaService, CapacityCache
├── executor/        ExecutorClient, K8sGpuExecutorClient, CloudExecutorClient, ExecutorDtos
├── event/           RunEventIngestor, RunEventService, RunWebSocketPublisher
├── job/             RunStatusPoller, ReconcilerJob, ComputeTargetHealthJob, RetentionJob
├── lineage/         LineageService
├── service/         TrainingTemplateService, TrainingRunService, MonitoringQueryService,
│                    PromotionService
├── rest/            TrainingTemplateController, TrainingRunController,
│                    TrainingMonitoringController, TrainingAdminController,
│                    TrainingInternalController
└── exception/       TrainingException hierarchy + TrainingGlobalExceptionHandler
```

Liquibase/DDL lives under `sv/icip-service/src/main/resources/db/changelog/training/` (Section 6).

---

## 4. Implementation steps (by requirement)

Work these roughly in order — entities first, then the state machine, then the pieces that depend on it. Each step is a coherent unit that can be developed and tested on its own.

### 4.1 DB entities + Liquibase  →  see Section 6

Define the JPA entities and the migration scripts **first**; everything else depends on them. Use `@Version` (`row_version`) for optimistic locking on `training_run` and `compute_target`. Validate all JSON columns in Java before writing (params against the template's JSON Schema; resources against a fixed shape).

### 4.2 Template APIs

- `TrainingTemplateService` + `TrainingTemplateController`: `GET/POST /templates`, `GET/PUT /templates/{id}`. `PUT` creates a **new version** (never mutates a published version).
- Store `param_schema` (JSON Schema draft 2020-12), `workflow_def`, `default_resources`, `eval_gates`, `retry_policy` as JSON. Validate the JSON Schema itself on save.
- Permissions: read = `training:run`, write = `training:admin` (Section 5.3). Every query scoped by `project_id`.

### 4.3 Run APIs

- `TrainingRunService.submit(...)`: validate `params` against the template's JSON Schema (add the **`networknt` json-schema-validator** dependency — it is not currently on the classpath), resolve the dataset reference, snapshot the template version, insert the run as **`QUEUED`** with `queued_at = now()`, publish a `RunQueuedEvent`, return **`202`** with `{ runId, state, queuePosition }`.
- Endpoints (FE contract from the design + monitoring sample):
  - `POST /runs` (submit) — `training:run`
  - `GET /runs?projectId&state&page` — paged list
  - `GET /runs/{id}` — detail with attempts + steps
  - `POST /runs/{id}/stop` — owner or `training:admin`
  - `POST /runs/{id}/resume` — owner
  - `GET /runs/{id}/logs?attempt&step&follow` — **proxied** from the executor (do not store logs)
  - `GET /runs/{id}/metrics?names&fromStep`
  - `GET /runs/{id}/checkpoints`, `POST /runs/{id}/checkpoints/{cid}/best`
  - `POST /runs/{id}/promote` — registers the model in the existing model registry (gate must have passed)
  - `GET /lineage/{kind}/{ref}?direction&depth`
- **Quota pre-check on submit:** if the request can *never* fit the project's quota (e.g. more GPUs than `max_concurrent_gpus`), reject with **`409 QUOTA_EXCEEDED`**; otherwise it simply queues (do not block).

### 4.4 Run state machine

- One `RunStateMachine` class owns **all** transitions; anything not in the allowed-transition table is rejected. Persist every transition.
- States: `QUEUED → ADMITTED → RUNNING → {SUCCEEDED | FAILED | RETRYING → QUEUED}` plus `CANCELLED` and `NEEDS_REVIEW`.
- `FAILED_PERMANENT` (SDK exit code **42**) goes `RUNNING → FAILED` with **no retry**.
- Each `RUNNING` period is exactly one `run_attempt` row; `RETRYING` closes it and the next admission opens a new one.
- Table-driven unit test: **every allowed transition passes, every forbidden one is rejected** (Section 8).

### 4.5 Queue & admission

- `AdmissionScheduler`: a **Quartz** job every **5 s**, **per compute target**, inside a MySQL advisory lock **`GET_LOCK('admit:<targetId>')`** so only one ICIP replica admits per target.
- Algorithm (ordering is the contract):
  1. `free = capacity(target).freeGpus` (cached ~30 s).
  2. `used[p] = Σ gpus of ADMITTED + RUNNING runs of project p on this target`.
  3. For each `QUEUED` run on the target ordered by `(priority DESC, queued_at ASC)`:
     - `continue` if `used[project] + need > quota[project].maxConcurrentGpus` (skip, don't block others);
     - `break` if `need > free` (head-of-line, keep order fair);
     - otherwise mark `ADMITTED` with an **optimistic lock on `row_version`**, submit to the executor, and update `used`/`free`.
- **Priority** is 0–100, capped by `gpu_quota.priority_ceiling`.
- **Submit failure after admission:** return the run to `QUEUED` with its **original `queued_at`**; count the failure against the target's circuit breaker; three open-circuit minutes → target `DEGRADED`.
- **Queue position** (for the UI) = index in the same ordering, counting only runs that could fit their project quota. Expose via `GET /queue?targetId` and in the submit response.

### 4.6 GPU quota & capacity

- `GET/PUT /quotas?projectId` (admin): read/write `gpu_quota` rows.
- `CapacityCache`: 30 s TTL over `ExecutorClient.capacity(target)` (`GET /api/v1/capacity`) — admission must not hammer the executor.
- `ComputeTargetHealthJob`: every 5 min call `/health` and `/capacity`; update `compute_target.status` (`HEALTHY | DEGRADED | UNREACHABLE`) and `last_checked_at`.
- `GET/POST/PUT /targets`, `POST /targets/{id}/test` (admin): CRUD + connectivity test for compute targets.

### 4.7 Executor integration

- Implement `ExecutorClient` + `K8sGpuExecutorClient` exactly as in Section 2.1.
- Wire **`RunStatusPoller`**: Quartz every **10 s** for `RUNNING` attempts — `GET /api/v1/tasks/{taskId}`; this complements push events so a lost callback never strands a run.
- Add **Resilience4j** (`resilience4j-spring-boot3` — not currently on the classpath) for retry + circuit breaker **per target**. Keep timeouts tight and never block a Quartz worker on a slow executor.

### 4.8 Event ingestion

- `RunEventIngestor` handles `POST /internal/runs/{id}/events`:
  1. Authenticate the **per-run token** (compare against the stored hash).
  2. **Dedupe on `idempotencyKey`** (unique index).
  3. Route by `type` to the appropriate handler (state, metric, step, checkpoint, evaluation, lineage).
  4. Append a **monotonic `sequence`** row to `training_run_event` (for the monitoring catch-up API, Section 4.13).
  5. Publish to the WebSocket (Section 4.12).
- **Metrics** are inserted with a **JDBC batch of 500** (do not insert one-by-one).
- Reject/ignore reports that would **regress** a terminal run.

### 4.9 Metrics & checkpoint persistence

- `run_metric` = time series; query by `(run_id, name, global_step)`. Add **LTTB down-sampling** at the read layer when a series exceeds ~5,000 points (keep the raw rows).
- `run_checkpoint` = saved training state: `global_step`, `epoch`, `uri`, `manifest_sha256`, `size_bytes`, `metrics` JSON, `is_best`, `deleted_at`.
- **Retention** (`RetentionJob`, nightly): keep the last N (`essedum.training.checkpoint.keep-last`, default 3) **plus** `is_best` **plus** the final checkpoint; delete the rest from storage and set `deleted_at`.
- `POST /runs/{id}/checkpoints/{cid}/best` marks the best checkpoint (exactly one per run).

### 4.10 Retry & resume

- Retry policy is **per template** (`retry_policy` JSON): `maxAttempts`, `backoffSeconds[]`, `retryOn[]`, `oomAction`.
- On `FAILED_RETRYABLE` (or the reconciler finding the Job gone): set `RETRYING`, close the current `run_attempt`, pick the **newest checkpoint whose manifest validates**, then re-enter admission after the backoff **with the original `queued_at`** (keeps its place).
- On the next admission, submit attempt N+1 with `resumeFrom` set → executor exports `ESSEDUM_RESUME_FROM`; the SDK restores model/optimizer/RNG and continues.
- `oomAction: REDUCE_BATCH` → halve the `batch_size` param on the next attempt if the template declares it.
- **Manual resume:** `POST /runs/{id}/resume {checkpointId}` → new attempt; idempotent via `Idempotency-Key`.
- When attempts are exhausted → `FAILED`, keep checkpoints.

### 4.11 Reconciliation & status poller

- `ReconcilerJob` (Quartz, every 60 s):
  - Any `ADMITTED`/`RUNNING` run with **no status update for 5 min** → check against the executor.
  - Job gone → treat as `FAILED_RETRYABLE`.
  - Executor unreachable **15 min** → mark target `UNREACHABLE`, **hold** runs (do not fail) until it returns or an admin fails them.
  - Jobs that exist but whose run is terminal in ICIP → delete.
- The executor's own 60 s reconcile posts state back; ICIP treats it as a **fact report** (never regresses a terminal run) and deletes Jobs it no longer considers active.

### 4.12 WebSocket events

- **Reuse the existing ICIP WebSocket** (`com.lfn.icip.icipwebeditor.config.WebSocketConfig`: STOMP simple broker on `/topic`, app prefix `/ws`, endpoint `/ws` with SockJS; gateway already routes `/ws/**` to ICIP). Do **not** add a second broker.
- Add `RunWebSocketPublisher` using `SimpMessagingTemplate` (same pattern as the existing `WebSocketController`).
- **Destination:** `/topic/training/deployments/{deploymentId}` (matches the monitoring sample). Emit `STATE_CHANGED`, `METRIC`, `LOG`, `STEP`, `CHECKPOINT` events with a `version` (the run's `row_version`) so the FE can drop out-of-order messages.
- The message payload shape follows the monitoring sample:

```json
{ "deploymentId": "dep-7f3a2c", "type": "STATE_CHANGED",
  "state": "COMPLETED", "version": 5, "timestamp": "2026-11-20T08:45:10Z" }
```

### 4.13 Monitoring / deployment APIs (from the `API FOR MONITORING` sample)

These are the **FE-facing read/write facade** over the run aggregate (`deploymentId` = run UUID). Implement them in `TrainingMonitoringController` on top of `MonitoringQueryService`, so the FE can refresh, catch up, chart, stop, resume and retry registration.

| Sample API | ICIP implementation |
|---|---|
| `GET /api/aip/training/deployments/{id}` | Run detail projection: `state`, `message`, `startedAt`, `finishedAt`, `failureReason`, `steps[]`, `evaluation`, `registration{state,modelId,failureReason}`, `allowedActions[]`, `version` |
| `GET /api/aip/training/deployments/{id}/events?afterSequence&limit` | Read `training_run_event` where `sequence > afterSequence` (append-only), return `{ events[], latestSequence }` |
| `GET /api/aip/training/deployments/{id}/metrics?name=` | `run_metric` series → `{ name, unit, points[{step,value,timestamp}] }` |
| `GET /api/aip/training/deployments/{id}/checkpoints` | `run_checkpoint` list → `{ checkpoints[{checkpointId,step,createdAt,valid}] }` |
| `POST /api/aip/training/deployments/{id}/stop` | Idempotent stop → `202 { operationId, deploymentId, state: "STOPPING", version }` |
| `POST /api/aip/training/deployments/{id}/resume` | Body `{checkpointId}` → `202 { operationId, deploymentId, attempt, state, version }` |
| `POST /api/aip/training/deployments/{id}/registration/retry` | Retry model registration only (no redeploy) → `202 { operationId, registration{state,modelId} }` |
| WS `/topic/training/deployments/{id}` | Section 4.12 |

- **Idempotency:** the three `POST`s accept an `Idempotency-Key` header; persist `(key → response)` in `training_idempotency` and replay the stored response for a repeat.
- **`registration` projection** is a small read model: `NOT_APPLICABLE | REGISTERING | REGISTERED | FAILED` (+ `modelId`, `failureReason`). "Retry" only re-runs the registry hand-off.
- **`allowedActions`** is derived from the current state (e.g. `STOP` only while `ADMITTED/RUNNING`; `RESUME` only when a valid checkpoint exists).

### 4.14 Integration tests

See Section 8.

---

## 5. Cross-cutting concerns

### 5.1 Exception handling (do this properly)

- Mirror the existing `mlops` pattern: a **`TrainingGlobalExceptionHandler`** (`@RestControllerAdvice`) plus a small exception hierarchy (`TrainingValidationException`, `QuotaExceededException`, `InvalidStateTransitionException`, `ExecutorUnavailableException`, `ResourceNotFoundException`, `IdempotencyConflictException`).
- **Error body** must match the monitoring sample:

```json
{ "status": 409, "code": "STATE_CONFLICT", "detail": "Deployment is not running", "retryable": false }
```

- Add the design's **RFC 7807** problem-details variant for the richer training APIs; keep `code` and `retryable` in both so the FE can branch consistently.
- **Status-code rules:** `409 QUOTA_EXCEEDED` only when a run can *never* fit; `409 STATE_CONFLICT` for illegal transitions/actions; `503` when the executor is unavailable; `422` for schema-invalid params; `404` for unknown ids.
- **Never leak secrets** (tokens, `credential_ref`) into error bodies or logs.

### 5.2 Optimization checklist

- **DB:** indexes as in Section 6 (queue lookup, project scan, metric series, event catch-up); JDBC **batch** metric inserts; **pagination** on all list APIs; connection pool sized for the poller + admission load.
- **Caching:** executor **capacity** cached ~30 s; template lookups cached; **never** cache run state in the app (the row is the truth).
- **Concurrency:** optimistic locking (`row_version`) on `training_run`; **advisory lock** per target for admission; treat the Quartz jobs as **idempotent** (safe to overlap across replicas).
- **IO:** proxied logs streamed in chunks; metrics **down-sampled** for charts; heavy work (event fan-out, WebSocket publish) **off the request thread**.
- **Resilience:** bounded retry + circuit breaker per target; tight timeouts so a slow executor never blocks admission/polling.

### 5.3 Security & permissions

- New USM permissions: **`training:run`**, **`training:admin`**, **`capacity:admin`**. Enforce with `@PreAuthorize` against the JWT claims the gateway forwards; **scope every query by `project_id`**.
- Executor endpoints: **ICIP service token only** (`X-Service-Token`; client-credentials from Keycloak, audience `essedum-training-executor`).
- `internal/runs/{id}/events`: **per-run token**, stored hashed, revoked when the attempt ends.
- Secrets: compute-target credentials are stored **by reference** (`credential_ref`) in the platform secret store and resolved at submit time — never written to `training_run` or logs.

---

## 6. Database implementation (separate section) + scripts

All training state lives in MySQL **`essedum_coredb`**, owned by ICIP. Migrations ship as **Liquibase changesets** under
`sv/icip-service/src/main/resources/db/changelog/training/` (the design's path). ICIP already uses Liquibase (`changelog-github-master.xml` + `changelog/`), so follow that convention and **include** the new master from the existing master.

### 6.1 Tables

| Table | Purpose |
|---|---|
| `training_template` | Reusable recipe (framework, image, `param_schema`, `workflow_def`, `default_resources`, `eval_gates`, `retry_policy`, `project_id`) |
| `compute_target` | Reachable training target (type, `executor_url`, `config`, `credential_ref`, `status`) |
| `gpu_quota` | Bounded share per project+target (`max_concurrent_gpus`, `priority_ceiling`, `gpu_hours_month`) |
| `training_run` | One requested training (DDL below) |
| `run_attempt` | One execution try of a run |
| `run_step` | Per-step state inside a workflow |
| `run_checkpoint` | Saved training state |
| `run_metric` | Metric time series |
| `step_cache` | Reusable step outputs (keyed by SHA-256) |
| `lineage_node` / `lineage_edge` | Lineage graph |
| `training_run_event` | **Append-only event log** (monotonic `sequence`) → powers the monitoring catch-up API |
| `training_idempotency` | Stores `(Idempotency-Key → response)` for stop/resume/registration-retry |

> `training_run_event` and `training_idempotency` are **additions** needed to satisfy the `API FOR MONITORING` sample; the rest come from the technical design.

### 6.2 Liquibase master (to create)

`sv/icip-service/src/main/resources/db/changelog/training/training-master.xml`

```xml
<?xml version="1.0" encoding="UTF-8"?>
<databaseChangeLog
    xmlns="http://www.liquibase.org/xml/ns/dbchangelog"
    xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
    xsi:schemaLocation="http://www.liquibase.org/xml/ns/dbchangelog
        http://www.liquibase.org/xml/ns/dbchangelog/dbchangelog-3.8.xsd">

    <include file="db/changelog/training/001-training-schema.xml"/>
    <include file="db/changelog/training/002-training-seed.xml"/>
</databaseChangeLog>
```

Then add one line to the existing ICIP master so it is applied:

```xml
<include file="db/changelog/training/training-master.xml"/>
```

### 6.3 Raw DDL script (for reference / non-Liquibase environments)

`db/changelog/training/001-training-schema.sql` (MySQL 8):

```sql
-- =====================================================================
-- MTaaS training orchestration schema  (MySQL 8, database: essedum_coredb)
-- =====================================================================

CREATE TABLE IF NOT EXISTS training_template (
  id                BIGINT       AUTO_INCREMENT PRIMARY KEY,
  name              VARCHAR(128) NOT NULL,
  version           INT          NOT NULL,
  framework         VARCHAR(24)  NOT NULL,           -- PYTORCH, HF, XGBOOST, CUSTOM
  image             VARCHAR(512) NOT NULL,
  entrypoint        VARCHAR(512) NULL,
  param_schema      JSON         NOT NULL,
  workflow_def      JSON         NOT NULL,
  default_resources JSON         NULL,
  eval_gates        JSON         NULL,
  retry_policy      JSON         NULL,
  project_id        BIGINT       NOT NULL,
  created_by        VARCHAR(128) NOT NULL,
  created_at        DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at        DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  active            TINYINT(1)   NOT NULL DEFAULT 1,
  UNIQUE KEY uk_template_name_version (name, version),
  KEY idx_template_project (project_id, active)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS compute_target (
  id              BIGINT       AUTO_INCREMENT PRIMARY KEY,
  name            VARCHAR(128) NOT NULL,
  type            VARCHAR(24)  NOT NULL,             -- K8S_GPU, SAGEMAKER, VERTEX, AZUREML
  executor_url    VARCHAR(512) NOT NULL,
  config          JSON         NULL,                 -- namespace, nodeSelector, tolerations, region
  credential_ref  VARCHAR(255) NULL,
  status          VARCHAR(16)  NOT NULL DEFAULT 'UNREACHABLE', -- HEALTHY, DEGRADED, UNREACHABLE
  last_checked_at DATETIME(3)  NULL,
  enabled         TINYINT(1)   NOT NULL DEFAULT 1,
  row_version     BIGINT       NOT NULL DEFAULT 0,
  created_at      DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at      DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  UNIQUE KEY uk_target_name (name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS gpu_quota (
  id                 BIGINT      AUTO_INCREMENT PRIMARY KEY,
  project_id         BIGINT      NOT NULL,
  compute_target_id  BIGINT      NOT NULL,
  max_concurrent_gpus INT        NOT NULL,
  priority_ceiling   SMALLINT    NOT NULL DEFAULT 50,
  gpu_hours_month    INT         NULL,
  created_at         DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at         DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  UNIQUE KEY uk_quota_project_target (project_id, compute_target_id),
  CONSTRAINT fk_quota_target FOREIGN KEY (compute_target_id) REFERENCES compute_target(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS training_run (
  id                   BIGINT       AUTO_INCREMENT PRIMARY KEY,
  run_uuid             CHAR(36)     NOT NULL UNIQUE,
  project_id           BIGINT       NOT NULL,
  template_id          BIGINT       NOT NULL,
  template_version     INT          NOT NULL,
  compute_target_id    BIGINT       NOT NULL,
  dataset_id           VARCHAR(128) NOT NULL,
  dataset_version      VARCHAR(64)  NOT NULL,
  params               JSON         NOT NULL,
  resources            JSON         NOT NULL,          -- {"gpus":2,"gpuType":"A100","cpu":"8","memory":"64Gi"}
  priority             SMALLINT     NOT NULL DEFAULT 50,
  state                VARCHAR(24)  NOT NULL,
  current_attempt      INT          NOT NULL DEFAULT 0,
  resume_checkpoint_id BIGINT       NULL,
  failure_reason       VARCHAR(1024) NULL,
  callback_token_hash  CHAR(64)     NULL,              -- SHA-256 of the per-run token
  registration_state   VARCHAR(24)  NOT NULL DEFAULT 'NOT_APPLICABLE', -- NOT_APPLICABLE/REGISTERING/REGISTERED/FAILED
  registered_model_id  BIGINT       NULL,
  registration_failure VARCHAR(1024) NULL,
  queued_at            DATETIME(3)  NOT NULL,
  admitted_at          DATETIME(3)  NULL,
  started_at           DATETIME(3)  NULL,
  ended_at             DATETIME(3)  NULL,
  created_by           VARCHAR(128) NOT NULL,
  row_version          BIGINT       NOT NULL DEFAULT 0, -- JPA @Version (optimistic locking)
  INDEX idx_run_queue   (compute_target_id, state, priority, queued_at),
  INDEX idx_run_project (project_id, state)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS run_attempt (
  id               BIGINT       AUTO_INCREMENT PRIMARY KEY,
  run_id           BIGINT       NOT NULL,
  attempt_no       INT          NOT NULL,
  executor_task_id VARCHAR(128) NULL,
  state            VARCHAR(24)  NOT NULL,
  exit_reason      VARCHAR(64)  NULL,
  failure_reason   VARCHAR(1024) NULL,
  started_at       DATETIME(3)  NULL,
  ended_at         DATETIME(3)  NULL,
  created_at       DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY uk_attempt_run_no (run_id, attempt_no),
  KEY idx_attempt_task (executor_task_id),
  CONSTRAINT fk_attempt_run FOREIGN KEY (run_id) REFERENCES training_run(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS run_step (
  id          BIGINT       AUTO_INCREMENT PRIMARY KEY,
  run_id      BIGINT       NOT NULL,
  attempt_no  INT          NOT NULL,
  step_name   VARCHAR(128) NOT NULL,
  state       VARCHAR(16)  NOT NULL,
  cache_key   CHAR(64)     NULL,
  cache_hit   TINYINT(1)   NOT NULL DEFAULT 0,
  output_uri  VARCHAR(1024) NULL,
  started_at  DATETIME(3)  NULL,
  ended_at    DATETIME(3)  NULL,
  KEY idx_step_run (run_id, attempt_no),
  CONSTRAINT fk_step_run FOREIGN KEY (run_id) REFERENCES training_run(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS run_checkpoint (
  id              BIGINT       AUTO_INCREMENT PRIMARY KEY,
  run_id          BIGINT       NOT NULL,
  global_step     BIGINT       NOT NULL,
  epoch           INT          NULL,
  uri             VARCHAR(1024) NOT NULL,
  manifest_sha256 CHAR(64)     NOT NULL,
  size_bytes      BIGINT       NULL,
  metrics         JSON         NULL,
  is_best         TINYINT(1)   NOT NULL DEFAULT 0,
  deleted_at      DATETIME(3)  NULL,
  created_at      DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  KEY idx_ckpt_run_step (run_id, global_step),
  CONSTRAINT fk_ckpt_run FOREIGN KEY (run_id) REFERENCES training_run(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS run_metric (
  id          BIGINT       AUTO_INCREMENT PRIMARY KEY,
  run_id      BIGINT       NOT NULL,
  name        VARCHAR(64)  NOT NULL,
  global_step BIGINT       NOT NULL,
  value       DOUBLE       NOT NULL,
  ts          DATETIME(3)  NOT NULL,
  KEY idx_metric_run_name_step (run_id, name, global_step),
  CONSTRAINT fk_metric_run FOREIGN KEY (run_id) REFERENCES training_run(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS step_cache (
  cache_key       CHAR(64)     NOT NULL PRIMARY KEY,   -- SHA-256
  project_id      BIGINT       NOT NULL,
  output_uri      VARCHAR(1024) NOT NULL,
  producer_run_id BIGINT       NULL,
  size_bytes      BIGINT       NULL,
  last_hit_at     DATETIME(3)  NULL,
  created_at      DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  KEY idx_cache_project (project_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS lineage_node (
  id         BIGINT       AUTO_INCREMENT PRIMARY KEY,
  kind       VARCHAR(24)  NOT NULL,   -- DATASET, CODE, IMAGE, CONFIG, RUN, CHECKPOINT, EVALUATION, MODEL
  ref        VARCHAR(512) NOT NULL,
  attributes JSON         NULL,
  created_at DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY uk_node_kind_ref (kind, ref(255))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS lineage_edge (
  id           BIGINT      AUTO_INCREMENT PRIMARY KEY,
  from_node_id BIGINT      NOT NULL,
  to_node_id   BIGINT      NOT NULL,
  relation     VARCHAR(24) NOT NULL,   -- USED, PRODUCED, DERIVED_FROM, EVALUATED
  created_at   DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY uk_edge (from_node_id, to_node_id, relation),
  KEY idx_edge_to (to_node_id),
  CONSTRAINT fk_edge_from FOREIGN KEY (from_node_id) REFERENCES lineage_node(id),
  CONSTRAINT fk_edge_to   FOREIGN KEY (to_node_id)   REFERENCES lineage_node(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Additions required by the API FOR MONITORING sample ------------------

CREATE TABLE IF NOT EXISTS training_run_event (
  id       BIGINT      AUTO_INCREMENT PRIMARY KEY,
  run_id   BIGINT      NOT NULL,
  sequence BIGINT      NOT NULL,          -- monotonic per run
  type     VARCHAR(32) NOT NULL,          -- STATE_CHANGED, METRIC, STEP, CHECKPOINT, LOG
  state    VARCHAR(24) NULL,
  payload  JSON        NULL,
  ts       DATETIME(3) NOT NULL,
  UNIQUE KEY uk_event_run_seq (run_id, sequence),
  CONSTRAINT fk_event_run FOREIGN KEY (run_id) REFERENCES training_run(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS training_idempotency (
  idempotency_key VARCHAR(128) NOT NULL PRIMARY KEY,
  run_id          BIGINT       NULL,
  operation       VARCHAR(32)  NOT NULL,   -- STOP, RESUME, REGISTRATION_RETRY
  response_json   JSON         NOT NULL,
  created_at      DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
```

### 6.4 Liquibase changeset (representative)

`db/changelog/training/001-training-schema.xml` — one `createTable` changeSet per table (IDs `training-001-...`), e.g.:

```xml
<changeSet id="training-001-training_run" author="mtass">
  <createTable tableName="training_run">
    <column name="id" type="BIGINT" autoIncrement="true"><constraints primaryKey="true"/></column>
    <column name="run_uuid" type="CHAR(36)"><constraints nullable="false" unique="true"/></column>
    <column name="project_id" type="BIGINT"><constraints nullable="false"/></column>
    <column name="state" type="VARCHAR(24)"><constraints nullable="false"/></column>
    <column name="row_version" type="BIGINT" defaultValueNumeric="0"><constraints nullable="false"/></column>
    <!-- ... remaining columns per the DDL above ... -->
  </createTable>
  <createIndex tableName="training_run" indexName="idx_run_queue">
    <column name="compute_target_id"/><column name="state"/>
    <column name="priority"/><column name="queued_at"/>
  </createIndex>
</changeSet>
```

> Rollback: provide a matching `002-training-rollback` (or `<rollback>` blocks) that drops the training tables — useful for local/test environments only.

### 6.5 Seed script (representative)

`db/changelog/training/002-training-seed.xml` — insert one `compute_target` (type `K8S_GPU`, `executor_url` = the training executor service) and a default `gpu_quota` for a demo project so admission can be exercised in dev/test.

### 6.6 Data-access notes

- Repositories: `TrainingRunRepository` (custom query for the queue: `state='QUEUED'` ordered by `priority DESC, queued_at ASC`), `RunMetricRepository` (series by name + `global_step >= fromStep`), `TrainingRunEventRepository` (`sequence > afterSequence`), plus one per other entity.
- **Lineage** traversal uses a **MySQL 8 recursive CTE** (`WITH RECURSIVE`), default depth 3, max 6 — implement as a native query, not in-memory.
- Use `@Version` on `training_run` / `compute_target`; the admission controller, status poller and user actions must all respect it.
- JSON columns are written/validated in Java before persist; never build JSON by string concatenation.

---

## 7. Configuration & deployment touch-points

### 7.1 API Gateway (required — the `/api/aip/**` prefix is **not** a catch-all)

Routes in `sv/api-gateway/src/main/resources/application.yml` are **explicit per prefix**; there is no `/api/aip/**` wildcard. Add:

```yaml
- id: icip-training
  uri: ${ICIP_SERVICE_URL:http://localhost:8082}
  predicates:
    - Path=/api/aip/training/**
```

The WebSocket route already exists (`/ws/**` → ICIP) and `/ws/**` is already in `open-paths`, so `/topic/training/deployments/{id}` needs no gateway change. Ensure `/api/aip/training/internal/**` is **not** exposed to the browser (keep it out of `open-paths` and enforce service-token auth in ICIP).

### 7.2 ICIP `application.yml`

```yaml
icip:
  container:
    training:
      executor:
        url: ${CONTAINER_TRAINING_EXECUTOR_URL:http://py-job-k8s-training-executer:5010}
      namespace: ${CONTAINER_NAMESPACE_TRAINING:vibe-training}   # already present
    minio:
      bucket: ${CONTAINER_MINIO_BUCKET:aiptest}                  # already present

essedum:
  training:
    admission:
      interval: 5s
    poller:
      interval: 10s
    reconciler:
      stale-after: 5m
    checkpoint:
      keep-last: 3
```

### 7.3 Python executor env (for reference)

`TRAINING_NAMESPACE`, `GPU_POOL_LABEL`, `STORAGE_ENDPOINT`, `STORAGE_BUCKET`, `MAX_JOB_SECONDS` (default 86400), `CPU_ONLY` (for GPU-less laptops).

### 7.4 Dependencies to add to ICIP `pom.xml`

- `com.networknt:json-schema-validator` (validate template params).
- `io.github.resilience4j:resilience4j-spring-boot3` (retry + circuit breaker per target).
- `org.liquibase:liquibase-core` if not already inherited from a shared module (ICIP has a Liquibase master but the dependency is declared in `usm-service`).
- Everything else (web, data-jpa, quartz, websocket, webflux/WebClient, validation, security, mysql) is **already present**.

### 7.5 Docker Compose / AKS (out of scope for Java, listed for completeness)

Add `py-job-k8s-training-executer` (port 5010) to `docker/docker-compose.yml`; add `aks-deployment/training-executor.yaml` + `training-namespace.yaml` (ServiceAccount, Role/ClusterRole, HPA, ResourceQuota, NetworkPolicy, PriorityClasses) as described in the design.

---

## 8. Testing strategy

- **Unit (JUnit 5 + Mockito):**
  - `RunStateMachine` — table-driven: **every** allowed transition passes, **every** forbidden one is rejected.
  - Admission ordering + quota arithmetic (skip vs break semantics; priority ceiling).
  - Retry/resume selection (newest valid checkpoint; `REDUCE_BATCH`).
  - Event ingestion dedupe on `idempotencyKey`; terminal-run regression rejected.
  - Error mapping → `{status, code, detail, retryable}`.
- **Contract:** ICIP's `ExecutorClient` tested against a **WireMock** stub generated from the executor `openapi.json` (paths, `X-Service-Token`, `TaskResponse`/`TaskStatus`/`FailureType`).
- **Integration (Testcontainers — MySQL):** submit → admit → event ingest → metric/checkpoint persisted → stop → resume; verify `training_run_event` sequencing and the monitoring endpoints end to end.
- **Concurrency:** two simulated ICIP replicas must not double-admit a run (advisory lock + optimistic lock).
- **WebSocket:** assert a `STATE_CHANGED` message lands on `/topic/training/deployments/{id}` with the correct `version`.

---

## 9. Suggested delivery order (thin slices)

1. DB entities + Liquibase + repositories (+ seed).
2. State machine + run/template APIs (submit returns `202` with a queue position).
3. `ExecutorClient` + contract tests against the WireMock stub.
4. Admission scheduler + quotas + capacity cache.
5. Event ingestion + metrics/checkpoints + status poller.
6. Retry/resume + reconciler + retention.
7. WebSocket publisher + monitoring/deployment facade + idempotency.
8. Lineage + promotion hand-off to the model registry.
9. Integration + concurrency tests; gateway route; config.

---

## 10. Open questions to confirm before coding

1. **`deploymentId` = run UUID** (recommended) or a separate deployments table?
2. Which **model registry** tables/API the promotion step writes to. **Resolved (verified 2026-12-11):** the registry is the table `mlfederatedmodels` (the table the Models UI reads). It is written today by `py-job-executer` at `POST /api/registry/v1/models` (`registry.py`, `registry_db.py`), which is disabled by default (`conf/conf.ini` → `[REGISTRY_DB_CONFIGS] enabled = False`). The Java `icip-service` has no entity for this table; the entity lives in `data-service`. **Recommended target:** `ModelRegistryGateway` gets an HTTP implementation that calls `py-job-executer` `/api/registry/v1/models`; the current `UnconfiguredModelRegistryGateway` stays until that is enabled. **Still to confirm:** `registry_db.py` defaults to database `aiplat`, while this design stores training state in `essedum_coredb`. The registry owners must confirm these are the same database before enabling the endpoint.
3. **State projection** for the FE: expose the internal state directly, or only the monitoring vocabulary (`RUNNING/COMPLETED/STOPPING/...`)?
4. **Service token** issuance: reuse the platform's existing client-credentials flow, or a dedicated `essedum-training-executor` audience?

---

## 11. Implementation status and pending work

Status below is for the committed code at **8fe7e534**. The working tree for this file matches that commit.

### 11.1 Status by step

| # | Step | Old status | Current status | What is still pending |
|---|------|-----------|----------------|-----------------------|
| 1 | Submit run API | Built | Built | Not run against a database |
| 2 | Validate params | Partial | Partial | Not checked against a real template |
| 3 | Queue, quota, admission | Built | Built | Not run |
| 4 | Executor creates GPU job | Built | Built | Python tests not run (Flask and kubernetes not installed in the test environment); no cluster test |
| 5 | Pod loads input data | Missing | Missing | No input path: the dataset service must return a storage location (S3) |
| 6 | Training SDK | Missing | Built | `essedum-train` is in the repo with 17 passing tests. Not yet in a trainer image |
| 7 | Events into ICIP | Built | Built | The SDK sends `X-Run-Token`, so S5 is closed in code. Not tested end to end |
| 8 | Status polling, stale check | Built | Built | Not run |
| 9 | Retry and resume | Partial | Partial | The SDK can resume from a valid checkpoint. Not tested with a real pod |
| 10 | Eval gate, NEEDS_REVIEW | Partial | Built | RUNNING → EVALUATING → SUCCEEDED/NEEDS_REVIEW is built. Admin approval is built: `POST /runs/{id}/approve` (training:admin) moves NEEDS_REVIEW to SUCCEEDED, records an APPROVED event with user and reason, and lets promotion proceed. Needs the USM role mapping for the URL and a run against a database |
| 11 | Promote to registry | Missing | Missing | Still a stub that always fails (S6) |
| 12 | Deploy endpoint | Not checked | Not checked | Unchanged, not verified |
| — | Stop and orphan cleanup | Partial | Built | The orphan sweep runs every 5 minutes. Not yet run |
| — | Auth | Partial | Partial | Shared secret, not Keycloak (S1). Decision pending |
| — | Pod credentials | Open | Open | Pods still receive platform storage keys (S2). Decision pending |
| — | Cloud targets | Missing | Missing | SageMaker, Vertex and Azure are not on the contract (S7) |
| — | Lineage | Partial | Partial | Depends on SDK events, which have not run yet |
| — | Live updates (WebSocket) | Partial | Partial | Subscription authorization not confirmed |
| — | Database schema | Partial | Partial | Changelog 003 (`display_name`) added. Not applied to a database |
| — | Training Studio UI | Missing | Missing | Mock screens are on the `mtaas_configuration_submission` branch. Front-end fixes are uncommitted in a worktree |
| — | Tests | Partial | Partial | SDK tests pass. Python executor tests not run. No Java tests for the training package |

### 11.2 Pending work, in priority order

**1. Input data path (S3). First blocker for a real run.**
- Fix: the dataset service returns a storage location (for example a MinIO/S3 prefix in bucket `aiptest`) for each dataset version.
- Store that location on the run at submit time, next to the `dataset_id` / `dataset_version` snapshot (§6.1).
- Pass it in the executor job spec; the SDK downloads from it into the pod.
- Done when one run reads a real dataset version.

**2. Auth and pod credentials (S1, S2). Needs a decision.**
- S1 options: keep the shared secret for dev only, or move to Keycloak client credentials with audience `essedum-training-executor` (§5.3, §10 Q4). Recommended: Keycloak.
  - Fix: create the Keycloak client, validate the JWT audience on the executor endpoints, remove the shared-secret config.
- S2 (pod credentials): at submit, mint a short-lived credential scoped to the run's prefix (STS or presigned URLs). Store it by reference (`credential_ref`), per §5.3.
  - Inject it into the pod and revoke it when the attempt ends.
  - Pods must stop receiving platform storage keys.

**3. Trainer image with the SDK.**
- Fix: add a trainer Dockerfile that installs `essedum-train`.
- Build and push the image, then point the training template at it.

**4. First end-to-end run.**
- Apply the Liquibase changesets, including 003 (`display_name`), to a dev `essedum_coredb`.
- Install the Python executor dependencies and run its tests.
- Run one job on a kind cluster with a fake GPU.
- Check: events arrive with `X-Run-Token`, status polling works, and the orphan sweep runs once by hand.

**5. Admin approval for NEEDS_REVIEW.**
- Done in code: `POST /runs/{id}/approve` (`TrainingRunController.approve`). Moves NEEDS_REVIEW to SUCCEEDED only; any other state returns 409. Promotion accepts approved runs whose gate failed. Tests: `RunStateMachineApprovalTest`, `RunLifecycleApproveTest`.
- Deviation from the design: the design says `@PreAuthorize`, but icip-service has no method security. Enforcement is the URL-based USM check in `CustomAuthorizationManager`, the same as `stop`.
- Still needed: USM must map `POST /api/aip/training/runs/*/approve` to `training:admin`. Until it does, the endpoint is denied for everyone (fail closed).

**6. Model registry (S6). The stub always fails.**
- Fix: add an HTTP `ModelRegistryGateway` that calls `py-job-executer` `POST /api/registry/v1/models` (§10 Q2).
- Before enabling it, confirm the database: the registry defaults to `aiplat`, but training state is in `essedum_coredb`.
- Then set `[REGISTRY_DB_CONFIGS] enabled = True` and replace `UnconfiguredModelRegistryGateway`.

**7. Training Studio UI.**
- Commit the uncommitted front-end fixes from the worktree.
- Bring in the mock screens from `mtaas_configuration_submission`.
- Wire templates, wizard, run detail, and capacity/quota screens to the read model (§4.13).

**8. Cloud executors (S7).** Deferred to design phase 6. No action now.

### 11.3 Open decisions

- Auth (S1): Keycloak client credentials, or keep the shared secret for dev?
- Pod credentials (S2): is run-scoped STS or presigned URLs acceptable?
- §10 Q1 (`deploymentId` = run UUID) and Q3 (state vocabulary for the UI) are still open.

# MTaaS UI API: implemented endpoints

This lists the backend endpoints built for the MTaaS UI, against the front-end contract `mtaas-ui-api-contract 1.md`, and for the deployment monitor (the front-end models in `shared-lib/.../deployment-monitor/deployment-monitor.models.ts`). For each endpoint it gives the request (parameters, headers and body), the response, and any mismatch with the front end.

Status: the contract endpoints are in commit `5a7233ed`. The deployment monitor was changed to the front-end field names after that commit and is not committed yet. Nothing has been run against a live database or executor.

## Common rules

| Item | Rule |
|---|---|
| Base path | `/api/aip/training` |
| Project scope | Every call is scoped to the caller's project. The UI sends it in the `Project` header on every request. A `projectId` query or body value is optional on reads, and must equal the header if sent (400 otherwise). |
| Missing header | 400 `VALIDATION_FAILED`, field `Project` |
| Errors | RFC 7807 `application/problem+json`: `type`, `title`, `status`, `detail`, `reason`, plus `code` and `retryable`. `fieldErrors` is included for validation errors. |
| Permissions | Writes are checked against USM role mappings for the URL. GET routes are not gated by role (see the note in each section). |
| Field names | camelCase JSON |

Error codes: `VALIDATION_FAILED` (400), `NOT_FOUND` (404), `FORBIDDEN` (403, deployment monitor only), `STATE_CONFLICT` (409), `QUOTA_EXCEEDED` (409), `IDEMPOTENCY_CONFLICT` (409), `EXECUTOR_UNAVAILABLE` (503, retryable).

---

## 1. GET `/templates`

Catalog of templates in the caller's project. Latest version of each template only. Disabled templates are included.

- **Request:** query `projectId` (optional). Header `Project`.
- **Response 200:** array of template objects:

```json
[{
  "id": 7, "name": "Hugging Face Text Fine-Tune", "version": 3,
  "framework": "PYTORCH",
  "image": "registry/trainer:1.4", "entrypoint": "python train.py",
  "projectId": 42, "createdBy": "alice", "createdAt": "2026-12-10T09:00:00",
  "enabled": true,
  "description": "Fine-tune a transformer for text classification.",
  "tags": ["nlp"],
  "paramSchema": { "type": "object", "properties": { } },
  "defaultResources": { "gpus": 1, "gpuType": "NVIDIA_A100", "cpu": "8", "memory": "32Gi" },
  "evalGates": null, "retryPolicy": null
}]
```

- **Mismatch:** `framework` accepts `PYTORCH`, `XGBOOST` and `CUSTOM`. The contract also lists `HF`, which is not an accepted value.
- **Mismatch:** `createdAt` has no `Z` suffix.

## 2. GET `/templates/{id}`

One template, including `paramSchema`.

- **Request:** path `id`. Query `projectId` (optional). Header `Project`.
- **Response 200:** the same object as in section 1.
- **Errors:** 404 `NOT_FOUND` if the template is not in the caller's project.
- **Mismatch:** the validator enforces `type`, `required`, `enum`, `minimum` and `maximum`. It does not enforce `minLength`, `maxLength` or `pattern`, although the UI renders them.

## Saved pipeline execution

`GET /templates/pipelines?org=<project-name>` lists saved `TrainingPipeline` options in the caller's project.
It requires the `Project` header and `training:run`. Each option contains `name`, `alias`, saved relative `files`,
and allowlisted training `settings`; it does not expose code contents or Git/connection credentials.

`POST /runs` accepts an optional `pipeline` object in addition to the existing template/dataset/resources fields:

```json
{
  "pipeline": {
    "name": "my-training-pipeline",
    "mode": "SDK",
    "entrypoint": "training/train.py:main",
    "datasetUri": "s3://aiptest/42/datasets/train.json"
  }
}
```

`mode` is `SCRIPT` (relative `.py` path) or `SDK` (relative `.py` path plus `:function`).
Omit `datasetUri` to export the selected platform dataset as a non-empty JSON array. For other connectors/formats,
provide a single file in the project's configured training-storage bucket. Code and data are copied into an immutable
per-run storage prefix before queuing. Limits: 1,000 files / 16 MiB code; 64 MiB dataset.
Snapshot creation failure rejects submission, with field errors or a retryable 503 for unavailable storage.

For pipeline runs the template supplies the runtime image, resource defaults, retry and evaluation policies;
its normal trainer entrypoint and parameter schema are not used. Pipeline parameters are a JSON object defined by
the pipeline code. Runtime images must include the updated SDK and required dependencies. Template-only submissions
retain their original behavior. The optional `pipelineName` label, if supplied, must match `pipeline.name`.

Run detail includes nullable `pipeline` execution metadata; cloning a pipeline run prefills its execution settings.
Cloning creates a **new snapshot of the pipeline's currently saved code**, while retaining the cloned dataset snapshot
unless the user chooses another dataset/file. Retries of the same run reuse its original code and dataset.
SCRIPT runs can be retried from the beginning, but cannot manually resume a training checkpoint.

See the platform [testing guide](../../../docs/MTaaS-Testing-Guide.md#48-run-a-saved-training-pipeline-through-mtaas)
for deployment prerequisites, script/SDK examples and acceptance tests.

## 3. GET `/targets`

Compute targets for the wizard dropdown.

- **Request:** none beyond the `Project` header.
- **Response 200:**

```json
[{ "id": 2, "name": "k8s-gpu-pool-b", "type": "K8S_GPU", "status": "HEALTHY",
   "enabled": true, "config": { "gpuTypes": ["NVIDIA_A100", "NVIDIA_H100"] } }]
```

- Disabled targets are included with `enabled: false`.
- The executor URL, credential reference and other config keys are never returned.
- **Mismatch:** none known. The `type` enum spelling is not yet confirmed against `K8S_GPU`.

## 4. GET `/quotas`

GPU quota rows for the caller's project, one per compute target.

- **Request:** query `projectId` (optional). Header `Project`.
- **Response 200:**

```json
[{ "id": 5, "projectId": 42, "computeTargetId": 2,
   "maxConcurrentGpus": 4, "priorityCeiling": 80, "gpuHoursMonth": null }]
```

- **Mismatch:** `id` is an extra field. Otherwise matches the contract.

## 5. GET `/queue`

Active runs on one target, in admission order.

- **Request:** query `targetId` (required). Header `Project`.
- **Response 200:**

```json
[{ "runId": "8f6c…", "projectId": 42, "state": "RUNNING", "gpus": 2, "priority": 50, "queuePosition": null },
 { "runId": "a1b2…", "projectId": null, "state": "QUEUED", "gpus": 1, "priority": 70, "queuePosition": 1 }]
```

- Includes `ADMITTED`, `RUNNING` and `QUEUED` runs. Terminal runs are excluded.
- Order: active runs first, then queued runs by priority (high first) and queue time (oldest first).
- `queuePosition` is set only for `QUEUED` rows. It counts only runs that fit their project's quota.
- **Privacy:** rows from other projects keep their place in the queue, with `projectId: null`. This is the answer to the contract's open question on cross-project rows.
- **Mismatch:** the contract lists one ordering for all rows. Active rows are listed first here.

## 6. POST `/runs`

Submit a training run.

- **Request headers:** `Project`. `Idempotency-Key` (optional). The same key returns the first response, so a retry creates no second run.
- **Request body:**

```json
{
  "projectId": 42, "templateId": 7, "templateVersion": 3, "computeTargetId": 2,
  "displayName": "resnet-cifar-v1",
  "dataset": { "id": "ds-cell-kpi", "version": "2026-11-10" },
  "params": { "epochs": 3, "optimizer": "adam", "useAmp": false },
  "resources": { "gpus": 2, "gpuType": "A100", "cpu": "8", "memory": "64Gi" },
  "priority": 50
}
```

Flat `datasetId` and `datasetVersion` are also accepted in place of `dataset`. `resources` is merged over the template's `defaultResources`.

- **Response 202:**

```json
{ "runId": "8f6c…", "state": "QUEUED", "queuePosition": 3, "priority": 50 }
```

- **Errors:**
  - 400 `VALIDATION_FAILED` with `fieldErrors` keyed `params.<name>`, `dataset.id`, `dataset.version`, `resources.gpus`, `priority`, `computeTargetId` ("target unavailable"), `templateId`, `projectId`.
  - 404 if the template is not in the project.
  - 409 `QUOTA_EXCEEDED` when the requested GPUs exceed `maxConcurrentGpus`, or when the project has no quota on the target.
  - 409 `STATE_CONFLICT` when `templateVersion` does not match the current version.
- **Behaviour:** priority above `priorityCeiling` is clamped. The response shows the value used.
- **Mismatches:**
  - A `templateVersion` mismatch returns 409, not a `fieldErrors` entry.
  - `cpu` and `memory` are not validated as Kubernetes quantities.
  - `dataset.version` is not checked against the dataset service, so "unknown version" is never returned.

## 7. GET `/runs`

Run list for the caller's project, newest first.

- **Request:** query `projectId` (optional), `state` (optional), `templateId` (optional), `page` (0-based, default 0), `size` (default 20, capped at 200). Header `Project`.
- **Response 200:** Spring page object:

```json
{ "content": [ { "runId": "8f6c…", "displayName": "resnet-cifar-v1", "projectId": 42,
                 "templateId": 7, "templateName": "Hugging Face Text Fine-Tune", "templateVersion": 3,
                 "datasetId": "ds-cell-kpi", "datasetVersion": "2026-11-10",
                 "resources": { "gpus": 2, "gpuType": "A100", "cpu": "8", "memory": "64Gi" },
                 "state": "QUEUED", "queuePosition": 3, "createdAt": "2026-11-24T09:00:00",
                 "priority": 50, "currentAttempt": 0, "startedAt": null, "endedAt": null,
                 "failureReason": null } ],
  "totalElements": 26, "totalPages": 3, "number": 0, "size": 10 }
```

- `queuePosition` is set only for `QUEUED` runs. `state` uses the UI vocabulary, with `EVALUATING` shown as `RUNNING`.
- The page also includes Spring's extra paging fields (`pageable`, `first`, `last`, `empty`, and so on).
- **Mismatches:**
  - `createdAt` has no `Z` suffix.
  - The `state` filter accepts the internal state names. The UI's eight states are a subset of those.

## 8. GET `/runs/{runId}`

Detail of one run, for the detail dialog and "Clone as new run".

- **Request:** path `runId`. Header `Project`.
- **Response 200:** every field from section 7, plus:

```json
{ "computeTargetId": 2, "computeTargetName": "k8s-gpu-pool-b", "priority": 50,
  "params": { "epochs": 3 },
  "attempts": [ { "attempt": 1, "state": "FAILED", "startedAt": "…", "finishedAt": "…", "message": "OOMKilled" } ],
  "steps": [ { "stepName": "train", "attemptNo": 1, "state": "SUCCEEDED", "cacheHit": false,
               "outputUri": null, "startedAt": "…", "endedAt": "…" } ],
  "evaluation": { "passed": true },
  "registration": { "state": "NOT_APPLICABLE", "modelId": null, "failureReason": null },
  "allowedActions": ["STOP"], "version": 4, "message": null, "finishedAt": null }
```

- **Errors:** 404 `NOT_FOUND` if the run is not in the caller's project.
- **Mismatches:**
  - `attempts[].state` and `steps[].state` use the internal names (`SUCCEEDED`, `FAILED`, `PENDING`, `RUNNING`, `SKIPPED`).
  - `createdAt` has no `Z` suffix.

## 9. GET `/datasets` (extra, used by the wizard)

Not in the contract. The UI can use the platform dataset service instead.

- **Request:** query `org` (required).
- **Response 200:** `[{ "id": "ds-cell-kpi", "name": "Cell KPI", "version": "3f9c1a2b7d04" }]`
- **Mismatch:** `version` is a 12-character fingerprint of the dataset's schema and attributes, not a real version. The contract's `/datasets/{id}/versions` endpoint is not built.

---

## Admin and action endpoints (same controllers, not in the contract)

These are built and used by the admin screens and the run actions. The contract does not list them.

| Method and path | Request | Response | Notes |
|---|---|---|---|
| POST `/templates` | `TemplateRequest` body | 201 template | Creates version 1 |
| PUT `/templates/{id}` | `TemplateRequest` body | 201 template | Creates the next version |
| GET `/targets/manage` | none | admin target list with `executorUrl` | Admin only (USM) |
| POST `/targets` | `TargetRequest` body | 201 target | |
| PUT `/targets/{id}` | `TargetRequest` body | target | |
| POST `/targets/{id}/test` | none | `{ "targetId", "healthy" }` | Calls the executor's health endpoint |
| PUT `/quotas` | `QuotaRequest` body | quota row | Upsert |
| GET `/quota-capacity` | query `projectId` (optional) | `{ projectId, quotaGpus, usedGpus, priorityCeiling, queuedRuns, freeGpus, estimatedWaitMinutes }` | `freeGpus` comes from the executor, cached about 30 s |
| POST `/runs/{id}/stop` | `Idempotency-Key` (optional) | 202 `ActionResponse` | Calls the executor's stop |
| POST `/runs/{id}/resume` | body `{ "checkpointId": 2 }` (optional) | 202 `ActionResponse` | Re-queues from a checkpoint |
| POST `/runs/{id}/approve` | body `{ "reason": "…" }` (optional) | 200 `ActionResponse` | NEEDS_REVIEW → SUCCEEDED. Needs USM mapping to `training:admin` |
| POST `/runs/{id}/promote` | none | `{ state, modelId, failureReason }` | Registry hand-off is a stub, so it fails |
| GET `/runs/{id}/logs` | query `attempt` (optional) | `{ runId, attempt, logs }` | Proxied from the executor |
| GET `/runs/{id}/logs/stream` | query `attempt`, `tail`, `follow` (all optional) | chunked `text/plain; charset=UTF-8` | Live log, streamed from the executor. See [Live logs](#live-logs) |
| GET `/runs/{id}/metrics` | query `names`, `fromStep` | metric series | |
| GET `/runs/{id}/checkpoints` | none | `{ checkpoints: [...] }` | |
| POST `/runs/{id}/checkpoints/{cid}/best` | none | checkpoint | |
| GET `/lineage/{kind}/{ref}` | query `direction`, `depth` | lineage graph | |

## Deployment monitor (`/deployments/{id}`)

Built for the front-end deployment monitor. The field names and state values are the front end's. `{id}` is the run UUID, which the front end calls the deployment id.

Ownership: an unknown id returns 404. An id that belongs to another project returns **403 `FORBIDDEN`** with the detail "You do not have permission to view this deployment". The front end shows "access denied" for 403.

### Deployment states

| Front-end state | Run states it covers |
|---|---|
| `DEPLOYING` | QUEUED, ADMITTED, RETRYING |
| `RUNNING` | RUNNING, EVALUATING |
| `COMPLETED` | SUCCEEDED, NEEDS_REVIEW |
| `STOPPED` | CANCELLED |
| `FAILED` | FAILED |
| `STOPPING` | not produced. Stop completes before the response, so the response already shows `STOPPED` |

Timestamps are ISO-8601 UTC with a `Z` suffix. The `message` field is human text, for example "Container is running", or the failure reason when the run failed.

### 1. GET `/deployments/{id}`

- **Request:** path `id`. Header `Project`.
- **Response 200:**

```json
{
  "deploymentId": "9b1e…", "state": "RUNNING", "message": "Container is running",
  "startedAt": "2026-11-20T08:33:06Z", "finishedAt": null, "failureReason": null,
  "steps": [ { "name": "train", "state": "RUNNING" }, { "name": "download", "state": "DONE" } ],
  "registration": { "state": "PENDING", "modelId": null, "failureReason": null },
  "allowedActions": ["STOP"],
  "version": 4
}
```

- `steps[].state`: `PENDING`, `RUNNING`, `DONE` (succeeded or skipped from cache), `FAILED`.
- `registration.state`: `PENDING` (not registered, including when the run has not finished), `REGISTERING`, `REGISTERED`, `FAILED`. `modelId` is a string.
- `allowedActions`: `STOP`, `RESUME`, `PROMOTE`, `REGISTRATION_RETRY`, `APPROVE`, as the run allows.

### 2. GET `/deployments/{id}/events`

- **Request:** path `id`. Query `afterSequence` (default 0), `limit` (default 50, max 1000). Header `Project`.
- **Response 200:**

```json
{ "events": [
    { "sequence": 11, "type": "STATE_CHANGED", "state": "RUNNING", "timestamp": "2026-11-20T08:33:20Z" },
    { "sequence": 12, "type": "METRIC", "name": "loss", "value": 0.42, "timestamp": "2026-11-20T08:34:00Z" } ],
  "latestSequence": 12 }
```

- Only `STATE_CHANGED` and `METRIC` events are returned. Step, checkpoint, evaluation and lineage events stay in the run's log.
- A `METRIC` event is taken from its last point when the payload carries a `points` array. An event without a name or a numeric value is skipped.
- `latestSequence` is the newest sequence of the run, including events not returned here, so the cursor can advance.

### 3. GET `/deployments/{id}/metrics`

- **Request:** path `id`. Query `name` (the metric name, for example `loss`). Header `Project`.
- **Response 200:**

```json
{ "name": "loss", "unit": "none",
  "points": [ { "step": 1, "value": 0.91, "timestamp": "2026-11-20T08:34:00Z" } ] }
```

- `unit` is `"none"` when the series has no unit.

### 4. GET `/deployments/{id}/checkpoints`

- **Request:** path `id`. Header `Project`.
- **Response 200:**

```json
{ "checkpoints": [ { "checkpointId": "2", "step": 2, "createdAt": "2026-11-20T08:35:00Z", "valid": true } ] }
```

- `checkpointId` is a string. Send the same string back on resume.

### 5. POST `/deployments/{id}/stop`

- **Request:** path `id`. Header `Project`. `Idempotency-Key` (optional). No body.
- **Response 202:**

```json
{ "operationId": "3f2…", "deploymentId": "9b1e…", "state": "STOPPED", "attempt": 1, "version": 5,
  "registration": { "state": "PENDING", "modelId": null, "failureReason": null } }
```

- `attempt` is the run's current attempt number.
- Stop is synchronous, so the response state is already `STOPPED`.
- 409 `STATE_CONFLICT` if the run is not stoppable.

### 6. POST `/deployments/{id}/resume`

- **Request:** path `id`. Header `Project`. `Idempotency-Key` (optional). Body (optional): `{ "checkpointId": "2" }`.
  - `checkpointId` must be the id of a checkpoint of this run. A non-numeric value returns 400 with `fieldErrors.checkpointId`.
  - Without a body, the newest valid checkpoint is used.
- **Response 202:**

```json
{ "operationId": "4a1…", "deploymentId": "9b1e…", "state": "DEPLOYING", "attempt": 2, "version": 6,
  "registration": { "state": "PENDING", "modelId": null, "failureReason": null } }
```

- 404 if the checkpoint is not in this run. 409 if the run is not resumable.

### 7. POST `/deployments/{id}/registration/retry`

- **Request:** path `id`. Header `Project`. `Idempotency-Key` (optional). No body.
- **Response 202:** the same shape as stop. `registration` is updated.
- Only retries the model-registry hand-off. It does not redeploy. 409 unless the run succeeded and its registration failed.

### 8. GET `/deployments/{id}/logs/stream`

Live log of a deployment, keyed by deployment id. Same behaviour as `GET /runs/{id}/logs/stream`; it only resolves the source from the id, in this order:

1. a training run UUID: the run's executor log;
2. the name of a container deployment (Deploy as Container): the log of its newest pod, read from Kubernetes (needs `get` on `pods/log` for icip-service, see `aks-deployment/monitor-rbac.yml`). A crash-looping pod serves the log of its last run, and `attempt` is ignored;
3. the name of an agent pipeline: the log of that pipeline's newest training run in the caller's project.

- **Request:** path `id`. Header `Project`. Query `attempt` (default: latest), `tail` (default 500, clamped to 1..100000), `follow` (default `false`).
- **Response 200:** `text/plain; charset=UTF-8`, chunked. Headers: `Cache-Control: no-cache, no-transform`, `X-Accel-Buffering: no`, `X-Log-Attempt: <attempt number>`.
- **Errors** (problem+json, nothing is streamed): 403 run of another project; 404 `NOT_FOUND` the source exists but has no log yet (queued, image pulling, container still being created) - the client waits and retries; 404 `LOGS_UNAVAILABLE` the id is neither a run, a container deployment nor a pipeline with runs - do not retry; 429 `TOO_MANY_REQUESTS` the caller already holds the maximum number of streams; 503 `EXECUTOR_UNAVAILABLE` the executor or the Kubernetes API cannot be reached, or the cluster refuses pod logs.

#### Live logs

- With `follow=false` the response is the last `tail` lines and ends. With `follow=true` it stays open and delivers new lines as the container writes them (the `fetch-inputs` container first, then `trainer`).
- A followed stream ends cleanly (normal end of body, not an error) when the container ends, after `essedum.training.log-stream.idle-timeout` without output (default 120 s), or at `max-duration` (default 30 min). Clients are expected to re-read the status and reconnect if the run is still live. A reconnect starts from the last `tail` lines again, so replace the buffer instead of appending.
- Once the first byte is sent the status is final: a failure after that ends the stream early, and the client reconnects.
- Logs are never stored; they are read from the executor on demand. They are shown as written, so trainer images must not print credentials.
- Limits per ICIP instance: `essedum.training.log-stream.max-per-user` (default 3) and `max-total` (default 50) open streams; beyond that the response is 429. Each open stream holds one request thread and one executor connection.
- Proxies must not buffer this path. The backend sends `X-Accel-Buffering: no`; `essedum-ui/nginx_shell.conf` also has a dedicated location (`proxy_buffering off`, `proxy_read_timeout 3600s`). The API gateway's 300 s response timeout is an idle timeout, longer than the 120 s stream idle limit.

### Live updates

- Topic: `/topic/training/deployments/{deploymentId}`
- Payload: `{ "deploymentId": "9b1e…", "type": "STATE_CHANGED", "state": "COMPLETED", "version": 5, "timestamp": "2026-11-20T08:45:10Z" }`
- `state` uses the deployment states above, and `timestamp` ends in `Z`.

---

## Mismatch summary against the contract

| Area | Contract | Implementation | Fix needed |
|---|---|---|---|
| Template framework | `HF` accepted | Not accepted | Add `HF` to the enum, or change the contract |
| Timestamps on the UI contract endpoints | `…Z` | `…` with no suffix | Serialize with a `Z` (UTC) |
| Queue ordering | One ordering | Active rows first | Agree with the UI, or change the order |
| Queue privacy | Open question | Other projects' rows with `projectId: null` | Confirm with the UI team |
| Submit: template version | Field error | 409 | Return a 400 field error on `templateVersion` |
| Submit: `cpu`, `memory` | K8s quantities | Not validated | Add a quantity check |
| Submit: dataset version | "unknown version" error | Not checked | Check against the dataset service |
| Schema: `minLength`, `maxLength`, `pattern` | Enforced by the UI | Not enforced by the backend | Add the three keywords to the validator |
| Dataset versions | `/datasets/{id}/versions` | Not built; fingerprint instead | Build the endpoint once the dataset service provides versions |
| Permissions | `training:run`, `training:admin`, `capacity:admin` in `getPermission('cip')` | Not seeded in USM | Seed the permissions and the URL mappings |
| Read gating | Enforced by role | Every GET passes the gateway for any authenticated user | Decide whether reads need role checks |

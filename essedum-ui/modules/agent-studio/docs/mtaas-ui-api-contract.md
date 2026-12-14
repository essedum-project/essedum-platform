# MTaaS UI → ICIP API contract (Training Configuration & Submission)

Everything the Angular UI (Agent Studio → Pipelines → MTaaS tab) calls, with the payloads and responses it expects.
Base path: `/api/aip/training` (UI builds URLs as `${envi}/training/...`; confirm `envi` resolves to `/api/aip`).
Auth: existing OIDC bearer token via the gateway. Every query must be scoped by the caller's project.
Errors: RFC 7807 `application/problem+json` (see section 9). JSON field names are camelCase.

Summary

| # | Method + path | Permission | UI use |
|---|---|---|---|
| 1 | GET `/templates` | training:run | Catalog, wizard step 1, run-list template filter |
| 2 | GET `/templates/{id}` | training:run | Template detail, wizard params form |
| 3 | GET `/targets` | training:run | Wizard compute-target dropdown |
| 4 | GET `/quotas?projectId` | training:run | Quota card, priority ceiling, quota check |
| 5 | GET `/queue?targetId` | training:run | Used GPUs, queued count, expected queue position |
| 6 | POST `/runs` | training:run | Submit |
| 7 | GET `/runs?projectId&state&templateId&page&size` | training:run | Run list, filters, pagination |
| 8 | GET `/runs/{runId}` | training:run | Run detail dialog, clone |
| 9 | Permissions | USM | Enable/disable Submit |
| 10 | Datasets | existing | No new endpoint |

## 1. GET /templates
Returns an array of enabled and disabled templates (UI greys out `enabled=false`).
```json
[{
  "id": 7, "name": "Hugging Face Text Fine-Tune", "version": 3,
  "framework": "HF",                      // PYTORCH | HF | XGBOOST | CUSTOM
  "description": "Fine-tune a transformer for text classification.",
  "enabled": true,
  "defaultResources": { "gpus": 1, "gpuType": "NVIDIA_A100", "cpu": "8", "memory": "32Gi" },
  "tags": ["nlp"],
  "paramSchema": { ...JSON Schema, see below... }
}]
```
`paramSchema` may be omitted in the list but must be present in #2. `param_schema` is also accepted by the UI.
List returns latest version of each template only.

## 2. GET /templates/{id}
Same object as above, `paramSchema` mandatory. 404 problem+json if unknown.

`paramSchema` subset the UI renders (draft 2020-12, flat object only):
```json
{ "type": "object",
  "required": ["epochs", "optimizer"],
  "properties": {
    "epochs":   { "type": "integer", "title": "Epochs", "default": 3, "minimum": 1, "maximum": 100 },
    "learningRate": { "type": "number", "default": 0.001, "minimum": 0.00001, "maximum": 1 },
    "optimizer":{ "type": "string", "enum": ["adam","sgd"], "enumNames": ["Adam","SGD"], "default": "adam" },
    "useAmp":   { "type": "boolean", "default": false },
    "notes":    { "type": "string", "maxLength": 200, "pattern": "^[\\w ]*$", "examples": ["baseline"] }
  } }
```
Supported keywords: type (string/number/integer/boolean), title, description, enum (+ optional `enumNames`), default, minimum, maximum, minLength, maxLength, pattern, examples, `required`. Nested objects/arrays/`$ref`/`oneOf` are NOT rendered; avoid them or tell the UI team.

## 3. GET /targets
```json
[{ "id": 2, "name": "k8s-gpu-pool-b", "type": "K8S_GPU",
   "status": "HEALTHY",                   // HEALTHY | DEGRADED | UNREACHABLE
   "enabled": true,
   "config": { "gpuTypes": ["NVIDIA_A100","NVIDIA_H100"] } }]
```
UI treats a target as selectable when `enabled && status != UNREACHABLE`. `config.gpuTypes` populates the GPU-type dropdown (empty array = CPU-only pool).
Do NOT return `credentialRef`, kubeconfig or executor URL to this endpoint.

## 4. GET /quotas?projectId=42
One `gpu_quota` row per target the project may use.
```json
[{ "projectId": 42, "computeTargetId": 2,
   "maxConcurrentGpus": 4, "priorityCeiling": 80, "gpuHoursMonth": null }]
```
UI picks the row whose `computeTargetId` equals the selected target. No row = "No GPU quota configured" and any GPU request is rejected client-side.

## 5. GET /queue?targetId=2
Queued, admitted and running runs on the target (all projects), in admission order (priority DESC, queued_at ASC).
```json
[{ "runId": "8f6c…", "projectId": 42, "state": "RUNNING", "gpus": 2, "priority": 50 },
 { "runId": "a1b2…", "projectId": 17, "state": "QUEUED",  "gpus": 1, "priority": 70, "queuePosition": 1 }]
```
UI computes from this list: used GPUs of the caller's project = sum of `gpus` where state ADMITTED|RUNNING; queued count = state QUEUED; expected position of a new run = count of QUEUED with `priority >= newPriority`, plus 1. Terminal runs must be excluded.
Open question for backend: returning other projects' runs leaks metadata. Acceptable alternative: return only the caller's project rows plus aggregate fields. If you do, tell the UI team and replace the list with `{ "queuedRuns": n, "projectUsedGpus": n, "positionForPriority": {...} }`.

## 6. POST /runs
Headers: `Idempotency-Key: train-<hash of body>` (same body ⇒ same key; a retry must not create a second run).
```json
{
  "projectId": 42, "templateId": 7, "templateVersion": 3, "computeTargetId": 2,
  "displayName": "resnet-cifar-v1",        // OPTIONAL, UI label; backend should store or ignore
  "dataset": { "id": "ds-cell-kpi", "version": "2026-11-10" },
  "params": { "epochs": 3, "optimizer": "adam", "useAmp": false },
  "resources": { "gpus": 2, "gpuType": "A100", "cpu": "8", "memory": "64Gi" },   // gpuType omitted when gpus = 0
  "priority": 50                            // integer 0-100, UI already caps at quota.priorityCeiling
}
```
`cpu` is a K8s quantity (`4`, `2.5`, `500m`); `memory` is `16Gi`, `512Mi`, `1G` etc.
Response `202 Accepted`:
```json
{ "runId": "8f6c…", "state": "QUEUED", "queuePosition": 3 }
```
Validation: params against `paramSchema`; reject with 400 + `fieldErrors` (section 9). Reject 409 `reason: QUOTA_EXCEEDED` only when requested gpus > `maxConcurrentGpus` (otherwise queue). Priority above ceiling should be clamped or rejected with fieldErrors `priority`.

## 7. GET /runs
Query: `projectId` (always sent), `state` (optional), `templateId` (optional), `page` (0-based), `size` (UI sends 10).
Spring-style page:
```json
{ "content": [ <run>, ... ], "totalElements": 26, "totalPages": 3, "number": 0, "size": 10 }
```
`<run>`:
```json
{ "runId": "8f6c…", "displayName": "resnet-cifar-v1", "projectId": 42,
  "templateId": 7, "templateName": "Hugging Face Text Fine-Tune", "templateVersion": 3,
  "datasetId": "ds-cell-kpi", "datasetVersion": "2026-11-10",
  "resources": { "gpus": 2, "gpuType": "A100", "cpu": "8", "memory": "64Gi" },
  "state": "QUEUED", "queuePosition": 3, "createdAt": "2026-11-24T09:00:00Z" }
```
(`gpus/gpuType/cpu/memory` at top level are also accepted instead of `resources`.) Sort `createdAt` DESC. `templateName` and `templateVersion` must be denormalised into each row. `queuePosition` only when state = QUEUED.
`state` values the UI knows: `QUEUED, ADMITTED, RUNNING, RETRYING, NEEDS_REVIEW, SUCCEEDED, FAILED, CANCELLED`. Anything else renders as "Pending". The `state` filter must accept exactly these.

## 8. GET /runs/{runId}
Everything in `<run>` plus:
```json
{ "computeTargetId": 2, "computeTargetName": "k8s-gpu-pool-b", "priority": 50,
  "params": { "epochs": 3 },
  "attempts": [ { "attempt": 1, "state": "FAILED", "startedAt": "…", "finishedAt": "…", "message": "OOMKilled" } ] }
```
Used for the detail dialog and for "Clone as new run" (UI prefills template, dataset, params, resources, target, priority from it). 404 problem+json if not found or not in caller's project.

## 9. Errors (RFC 7807)
```json
{ "type": "https://essedum.io/problems/quota-exceeded", "title": "Quota exceeded",
  "status": 409, "detail": "Requested 8 GPUs but the project quota on this target is 4.",
  "reason": "QUOTA_EXCEEDED" }
{ "title": "Validation failed", "status": 400, "detail": "Invalid parameters",
  "fieldErrors": { "params.epochs": ["must be <= 100"], "dataset.version": ["unknown version"],
                   "resources.gpus": ["must be >= 0"], "computeTargetId": ["target unavailable"] } }
```
`fieldErrors` keys the UI maps to controls: `params.<name>`, `resources.<name>`, `dataset.id`, `dataset.version`, `computeTargetId`, `priority`, `displayName`, `templateId`, `templateVersion`. `title` and `status` are mandatory (UI detects problem+json by them).

## 10. Permissions
UI reads the user's authorities via the existing `getPermission('cip')` call and checks for the strings `training:run`, `training:admin`, `capacity:admin`. Backend/USM must (a) define these permissions and (b) include them in that response. Please confirm the exact strings. Backend must still enforce them with `@PreAuthorize`; the UI check is cosmetic.

## 11. Datasets
No new endpoint. UI uses the existing dataset service (`getDatasetsByOrg`). Today each dataset exposes one version (its `version` field). If you want multiple versions per dataset in the wizard, we need an endpoint such as `GET /datasets/{id}/versions → ["v1","v2"]`. Say if you will provide it.

## Open questions for the backend developer
1. Is `displayName` going to be stored? (UI shows it in the run list and detail.)
2. `/queue`: cross-project rows or aggregates only (section 5)?
3. Confirm permission strings and that they reach `getPermission('cip')`.
4. Priority above ceiling: clamp or reject?
5. Template `paramSchema` limited to the flat subset in section 2, OK?
6. WebSocket/live status is Anushka's scope, not used by this UI.

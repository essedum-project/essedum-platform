# MTaaS Training Orchestration — ICIP Backend Implementation Plan

| Item | Value |
|---|---|
| Status | Plan only. **No code has been changed.** |
| Date | 2026-12-02 |
| Owner module | `sv/icip-service` (package `com.lfn.icip.training`) |
| Inputs | `Essedum MTaaS — Technical Design.docx` and `Essedum MTaaS — Technical Implementation Design 1.docx` (byte-identical; read once), `mtaas-ui-api-contract 1.md` (UI → ICIP contract), `API FOR MONITORING (1).txt` (deployment monitoring contract) |
| Audience | Java backend developers, Python executor developers, UI team leads, QA |

---

## 1. Executive summary

The design is sound: ICIP owns run state, quotas and admission; executors are stateless adapters; the database is the source of truth; and every state change goes through one state machine. The code base already has most of the building blocks (Spring Boot 3-style web, JPA, Liquibase in the root POM, Quartz, STOMP WebSocket, WebFlux, method security, SSRF-checked outbound calls). The work is additive: a new `com.lfn.icip.training` package, new tables, a new gateway route and a few config and dependency additions.

Before implementation, six things need decisions or corrections. They are the most important output of this review:

1. **The gateway has no route for `/api/aip/training/**`.** The design says "the existing gateway rule for `/api/aip/**` covers it". It does not. Only specific prefixes are routed (`/api/aip/service/**`, `/api/aip/datasets/**`, …). A new additive route is required.
2. **The "API FOR MONITORING" contract describes a different flow.** It uses `deployments`, socket.io, and the states `STOPPING`, `DEPLOYING`, `COMPLETED`, `SUCCESS`, which do not exist in the training state machine. Its socket belongs to the builder service (the repo contains `adk-code-builder-deployer/` and `aks-deployment/builder-deployment.yml`). It must be confirmed whether "deployment" means "training run" before those endpoints are built in ICIP (see §3.3, decision D1).
3. **Error format conflict.** The UI contract requires RFC 7807 `application/problem+json`. The monitoring contract's "ERROR FORMAT (all NEW APIs)" uses `{status, code, detail, retryable}`. Recommendation: use RFC 7807 everywhere and add `code` and `retryable` as extension members (D2).
4. **The UI cannot display `EVALUATING`.** The design state machine (diagram, 9 states) includes `EVALUATING`. The UI list (`QUEUED, ADMITTED, RUNNING, RETRYING, NEEDS_REVIEW, SUCCEEDED, FAILED, CANCELLED`) does not, and any unknown state renders as "Pending". Either the UI adds it, or ICIP reports `RUNNING` during evaluation (D3).
5. **Stop/resume/retry idempotency** is required by both contracts (`Idempotency-Key`) but is not in the design's table list. A `training_idempotency` table is added (§4.2).
6. **Security gaps in the design:** the design relies on `@PreAuthorize` only, but the existing request path is also gated by `CustomAuthorizationManager` (which requires a project header and role mapping). Also, the STOMP endpoint has no per-subscription authorization, so a connected client could subscribe to any run's topic. Both must be handled (§8).

**Recommended delivery order:** (0) decisions and gateway route → (1) schema + state machine + run/template/target/quota/queue APIs → (2) admission, quota and executor client against a WireMock stub → (3) internal events, metrics, checkpoints, WebSocket → (4) stop/resume/retry and reconciliation → (5) monitoring contract (after D1) → (6) integration tests (Testcontainers + kind) → (7) lineage and promotion (later phase, not required by the UI contract).

---

## 2. Current state of the repository (verified)

| Area | Finding | Implication |
|---|---|---|
| Java modules | `sv/icip-service` (Spring Boot, Java), `sv/api-gateway`, `sv/usm-service`, `sv/data-service` | New code goes into `icip-service` only. |
| Root POM | Liquibase `4.8.0` (`liquibase-core`) is declared in `sv/pom.xml`. | No new Liquibase dependency needed. |
| ICIP POM | Includes `spring-boot-starter-quartz`, `spring-boot-starter-webflux`, `spring-boot-starter-websocket`, `spring-boot-starter-data-jpa`, `spring-boot-starter-validation`, `spring-boot-starter-actuator`, `micrometer-registry-prometheus`, `okhttp`. | WebClient, JPA, STOMP, Micrometer are available. |
| Missing deps | **No** Resilience4j and **no** `networknt` JSON-schema validator in `sv/pom.xml` or the ICIP POM. | Must be added (see §10.1). |
| Liquibase runtime | `spring.liquibase.enabled: false` in `application-mysql.yml` (the other profiles were not checked for this value). | Training schema needs its own enabled Liquibase bean or a DBA script (see §4.1). |
| Quartz | `spring.quartz.job-store-type: memory` in `application-mysql.yml`; there is also `ICIPQuartzDbConfig` and existing `RescheduleExistingSchedulesJob*`. | Quartz is shared with existing jobs. Prefer Spring `@Scheduled` plus a MySQL advisory lock so existing scheduling is untouched (decision D5). |
| WebSocket | `WebSocketConfig`: STOMP endpoint `/ws` (SockJS), simple broker `/topic`, app prefix `/ws`. No per-subscription auth interceptor. | Training events use `/topic/training/...`. Authorization of subscriptions must be added (§8). |
| Outbound executor calls | `ICIPRemoteExecutorJob` builds OkHttp requests with a URL from connection details, validated by `SsrfProtectionUtil.safeUrl(url, allowedHosts)` (`com.lfn.icip.dataset.util.SsrfProtectionUtil`). | Reuse `SsrfProtectionUtil` for `compute_target.executor_url`. |
| Existing Python executor paths | ICIP uses `/api/service/v1/pipelines/training/{automl,custom_script,train,list,…}` (`ICIPPluginConstants`, `ICIPMlopsController`). | Name collision risk with `/api/aip/training`. Different path, but document the difference clearly. |
| Python executor (`py-job-executer/`) | Has **no** training-run endpoints (`/training/runs`, `/capacity`, …). The Kubernetes GPU executor (`py-job-k8s-training-executer`) does not exist in this repo. | Java integration must be tested with WireMock until the executor exists. |
| Gateway | `application.yml` routes `/api/aip/service/**`, `/api/aip/datasets/**`, … and `/ws/**` → ICIP. **No `/api/aip/training/**` route.** | Add a route (§9). |
| Gateway secret | `sv/api-gateway/src/main/resources/application.yml` contains a plain `config.service-auth.access-token` value. | Observation only (not changed). It conflicts with the AGENTS.md rule on hard-coded secrets and must move to the secret store. |
| Method security | `@EnableMethodSecurity` is on in `CustomAuthSecurityConfig`. No `@PreAuthorize` is used in ICIP today. | `@PreAuthorize` is available for the new controllers. |
| URL authorization | `CustomAuthorizationManager` lets all GETs through for authenticated users, whitelists some paths, and otherwise requires `projectId` header plus a mapped role. | New `/api/aip/training/**` endpoints go through the project-role check. Internal endpoints need an explicit allow rule (§8). |
| Path prefix | `icip.pathPrefix: api/aip`. | Controllers use `/${icip.pathPrefix}/training` or the literal `/api/aip/training`. |

---

## 3. Reconciling the three input documents

### 3.1 Design vs. UI contract (`mtaas-ui-api-contract 1.md`)

| Topic | Design | UI contract | Resolution |
|---|---|---|---|
| Base path | `/api/aip/training/**` | same | Agreed. Add gateway route. |
| Templates | GET list, POST create, GET/PUT by id (PUT = new version) | GET list (includes disabled, `enabled` flag), GET by id with `paramSchema` mandatory | Implement GET list (latest version per template, including disabled), GET by id; POST/PUT as `training:admin`. |
| `paramSchema` subset | Pydantic / networknt validator | Flat draft-2020-12 subset only; nested/`$ref`/`oneOf` not rendered | Validate with networknt; **reject** templates that use unsupported keywords on create (admin-time check), so the UI never receives an unrenderable schema. |
| Targets | GET/POST/PUT, `POST /targets/{id}/test` | GET list; hide `credentialRef`, kubeconfig, `executorUrl` | Two DTOs: admin DTO (full) and user DTO (safe subset). **Never** return `credential_ref` or `executor_url` from `GET /targets`. |
| Quotas | GET/PUT `/quotas?projectId` | GET `/quotas?projectId` returns rows with `computeTargetId`, `maxConcurrentGpus`, `priorityCeiling`, `gpuHoursMonth` | As designed. |
| Queue | `GET /queue?targetId` | Returns runs of **all** projects; open question on leakage | **Decision D4**: return caller's own project rows plus aggregates only. |
| Submit | `POST /runs` → 202 `{runId, state, queuePosition}` | Adds `displayName`, `Idempotency-Key`, `priority` clamp/reject question, `gpuType` as `A100` (not `NVIDIA_A100`) | Store `display_name`; idempotency table; priority and GPU-type rules in D6/D7. |
| Run list | `GET /runs?projectId&state&page` | `projectId`, `state`, `templateId`, `page`, `size` (UI uses 10); Spring page shape; `createdAt DESC` | Add `templateId` filter; denormalise `template_name`, `template_version`, `gpus`, `gpu_type`. |
| Run detail | `GET /runs/{id}` with attempts and steps | Adds `computeTargetName`, `priority`, `params`, `attempts[]` | Fine. `computeTargetName` via join. |
| Errors | RFC 7807 | RFC 7807 with `fieldErrors`, `reason` | Agreed. Add `reason` and `code` as members. |
| Permissions | `training:run`, `training:admin`, `capacity:admin` | Same strings, via `getPermission('cip')` | USM seed required (§10.3). |
| Datasets | Existing `getDatasetsByOrg` | Single `version` per dataset; asks whether to add versions endpoint | Not implemented in this scope (owned by dataset service). Open question O6. |
| WebSocket | `RunWebSocketPublisher` on `/api/aip/ws/{runId}` | "WebSocket/live status is out of scope for this UI" | Implement publisher on the existing STOMP broker, topic `/topic/training/runs/{runUuid}`. |

### 3.2 Design state machine vs. UI state list

| Design (diagram, 9 states) | UI-known states | Gap |
|---|---|---|
| QUEUED, ADMITTED, RUNNING, **EVALUATING**, RETRYING, NEEDS_REVIEW, SUCCEEDED, FAILED, CANCELLED | QUEUED, ADMITTED, RUNNING, RETRYING, NEEDS_REVIEW, SUCCEEDED, FAILED, CANCELLED | `EVALUATING` renders as "Pending" in the UI. Decision D3. |

The diagram also has **no edge from FAILED or CANCELLED back to QUEUED**, but the text requires a manual resume from the last checkpoint ("When attempts are exhausted the run becomes FAILED and keeps its checkpoints so a user can resume manually") and the API has `POST /runs/{id}/resume`. The state machine in §5 adds `FAILED → QUEUED` and `CANCELLED → QUEUED` for resume only, and the diagram should be updated to match.

### 3.3 Monitoring contract (`API FOR MONITORING (1).txt`)

| # | Monitoring item | Maps to | Status |
|---|---|---|---|
| 1 | Deploy over socket.io to `builder-service`; `pipeline_status` gains `deploymentId` | **Builder service** (not ICIP) | Out of ICIP scope. Needs owner confirmation (D1). |
| 2 | `GET /api/aip/training/deployments/{deploymentId}` | Run detail, aliased (if D1 = same entity) | Blocked on D1. |
| 3 | Topic `/topic/training/deployments/{deploymentId}` | `RunWebSocketPublisher` (STOMP) | socket.io vs STOMP mismatch: frontend must use STOMP for ICIP topics. Blocked on D1. |
| 4 | `GET …/deployments/{id}/events?afterSequence&limit` | `training_run_event` table (per-run `seq`) | Implementable: this is a generic event log. |
| 5 | `GET …/deployments/{id}/metrics?name=loss` | `training_run_metric` | Implementable. Parameter is `name` (singular); design uses `names` plural. Support both. |
| 6 | `GET …/deployments/{id}/checkpoints` (`checkpointId`, `step`, `createdAt`, `valid`) | `training_run_checkpoint` | Implementable. Map `checkpoint_key` → `checkpointId`. |
| 7 | `POST …/stop` → 202 `{operationId, state: STOPPING, version}` | Stop endpoint | Add `STOPPING` as a transient state (not in the design). Decision D3b. |
| 8 | `POST …/resume` body `{checkpointId}` → 202 `{attempt, state: DEPLOYING}` | Resume endpoint | `DEPLOYING` is not a training state; map to `QUEUED`/`ADMITTED`. Decision D3b. |
| 9 | `POST …/registration/retry` | Promotion retry (later phase) | Out of current scope; depends on model registry hand-off. |

Other monitoring details to honour: `version` (optimistic lock counter, which is `training_run.row_version`), `operationId` (the idempotency record id), `steps[]` with `INIT/DOWNLOAD/BUILD/DEPLOY` (builder steps, not training workflow steps), `evaluation`, `registration`, `allowedActions`.

---

## 4. Database (MySQL `essedum_coredb`, owned by ICIP)

### 4.1 Liquibase setup

The root POM already provides `liquibase-core`. The `mysql` profile sets `spring.liquibase.enabled: false`, so the schema must not depend on the global Liquibase bean.

**Recommended approach**

- Add `db/changelog/training/db.changelog-training-master.xml` in `sv/icip-service/src/main/resources/`, including numbered changelog files `001-…` to `006-…`.
- Add a dedicated `SpringLiquibase` bean (in `TrainingLiquibaseConfig`) that runs only when `essedum.training.liquibase.enabled=true`. Use a separate change-log table `training_databasechangelog` (and lock table) so nothing collides with other Liquibase usage.
- Bind it to the same `DataSource` that ICIP uses for `essedum_coredb` (confirm the bean name; the module has one or more datasource configurations).

**Fallback** for DBAs who run DDL manually: the same changesets exported as `training-schema.sql` (generated with `liquibase updateSQL`).

Example master file (to be created, not created yet):

```xml
<databaseChangeLog xmlns="http://www.liquibase.org/xml/ns/dbchangelog"
                   xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
                   xsi:schemaLocation="http://www.liquibase.org/xml/ns/dbchangelog
                   http://www.liquibase.org/xml/ns/dbchangelog/dbchangelog-4.8.xsd">
    <include file="db/changelog/training/001-training-catalog.xml" relativeToChangelogFile="false"/>
    <include file="db/changelog/training/002-training-run.xml" relativeToChangelogFile="false"/>
    <include file="db/changelog/training/003-training-run-children.xml" relativeToChangelogFile="false"/>
    <include file="db/changelog/training/004-training-events-idempotency.xml" relativeToChangelogFile="false"/>
    <include file="db/changelog/training/005-training-lineage-cache.xml" relativeToChangelogFile="false"/>
    <include file="db/changelog/training/006-training-seed-dev.xml" relativeToChangelogFile="false" context="dev"/>
</databaseChangeLog>
```

Each changeset uses an explicit `id` and `author` and a `rollback` block. Seed data is in a `context="dev"` changeset so it never runs in production.

### 4.2 DDL (MySQL 8)

Differences from the design DDL are marked **[changed]** or **[new]** with the reason.

```sql
-- 001 training-catalog
CREATE TABLE training_template (
  id                BIGINT AUTO_INCREMENT PRIMARY KEY,
  template_key      VARCHAR(128)  NOT NULL,                  -- stable name across versions [new]
  name              VARCHAR(255)  NOT NULL,
  version           INT           NOT NULL,
  framework         VARCHAR(16)   NOT NULL,                  -- PYTORCH|HF|XGBOOST|CUSTOM
  image             VARCHAR(512)  NOT NULL,
  entrypoint        VARCHAR(512)  NOT NULL,
  description       VARCHAR(2000) NULL,
  tags              JSON          NULL,
  enabled           TINYINT(1)    NOT NULL DEFAULT 1,
  param_schema      JSON          NOT NULL,
  workflow_def      JSON          NULL,
  default_resources JSON          NOT NULL,
  eval_gates        JSON          NULL,
  retry_policy      JSON          NULL,
  project_id        BIGINT        NOT NULL DEFAULT 0,        -- 0 = global [changed: NULL breaks UNIQUE]
  created_by        VARCHAR(128)  NOT NULL,
  created_at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY uk_template_version (template_key, project_id, version),
  KEY idx_template_latest (template_key, project_id, version DESC)
);

CREATE TABLE compute_target (
  id              BIGINT AUTO_INCREMENT PRIMARY KEY,
  name            VARCHAR(128)  NOT NULL UNIQUE,
  type            VARCHAR(16)   NOT NULL,                    -- K8S_GPU|SAGEMAKER|VERTEX|AZUREML
  executor_url    VARCHAR(512)  NOT NULL,
  config          JSON          NULL,                        -- gpuTypes, namespace, nodeSelector, region
  credential_ref  VARCHAR(255)  NULL,                        -- reference only, never the secret
  status          VARCHAR(16)   NOT NULL DEFAULT 'HEALTHY',  -- HEALTHY|DEGRADED|UNREACHABLE
  enabled         TINYINT(1)    NOT NULL DEFAULT 1,
  last_checked_at DATETIME(3)   NULL,
  created_at      DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at      DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3)
);

CREATE TABLE gpu_quota (
  id                  BIGINT AUTO_INCREMENT PRIMARY KEY,
  project_id          BIGINT   NOT NULL,
  compute_target_id   BIGINT   NOT NULL,
  max_concurrent_gpus INT      NOT NULL,
  priority_ceiling    SMALLINT NOT NULL DEFAULT 80,
  gpu_hours_month     DECIMAL(10,2) NULL,
  UNIQUE KEY uk_quota_project_target (project_id, compute_target_id),
  CONSTRAINT fk_quota_target FOREIGN KEY (compute_target_id) REFERENCES compute_target(id),
  CONSTRAINT chk_quota_gpus CHECK (max_concurrent_gpus >= 0),
  CONSTRAINT chk_quota_priority CHECK (priority_ceiling BETWEEN 0 AND 100)
);
```

```sql
-- 002 training-run
CREATE TABLE training_run (
  id                   BIGINT AUTO_INCREMENT PRIMARY KEY,
  run_uuid             CHAR(36)      NOT NULL UNIQUE,         -- public id (UI "runId")
  project_id           BIGINT        NOT NULL,
  display_name         VARCHAR(128)  NULL,                    -- [new] UI contract Q1: store it
  template_id          BIGINT        NOT NULL,
  template_name        VARCHAR(255)  NOT NULL,                -- [new] denormalised for run list
  template_version     INT           NOT NULL,
  compute_target_id    BIGINT        NOT NULL,
  dataset_id           VARCHAR(128)  NOT NULL,
  dataset_version      VARCHAR(64)   NOT NULL,
  params               JSON          NOT NULL,
  resources            JSON          NOT NULL,                -- {"gpus":2,"gpuType":"NVIDIA_A100",...}
  gpus                 INT           NOT NULL DEFAULT 0,      -- [new] SQL-summable copy of resources.gpus
  gpu_type             VARCHAR(64)   NULL,                    -- [new] canonical NVIDIA_* (D6)
  priority             SMALLINT      NOT NULL DEFAULT 50,
  state                VARCHAR(24)   NOT NULL,
  current_attempt      INT           NOT NULL DEFAULT 0,
  max_attempts         INT           NOT NULL DEFAULT 1,      -- [new] copied from retry_policy at submit
  resume_checkpoint_id BIGINT        NULL,
  next_retry_at        DATETIME(3)   NULL,                    -- [new] backoff deadline
  failure_reason       VARCHAR(1024) NULL,
  last_event_seq       BIGINT        NOT NULL DEFAULT 0,      -- [new] per-run event sequence counter
  queued_at            DATETIME(3)   NOT NULL,
  admitted_at          DATETIME(3)   NULL,
  started_at           DATETIME(3)   NULL,
  ended_at             DATETIME(3)   NULL,
  created_by           VARCHAR(128)  NOT NULL,
  created_at           DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  row_version          BIGINT        NOT NULL DEFAULT 0,      -- JPA @Version
  -- admission ordering: priority DESC, queued_at ASC [changed: DESC in index]
  KEY idx_run_queue (compute_target_id, state, priority DESC, queued_at),
  KEY idx_run_project_state (project_id, state, created_at),   -- run list filter + sort [changed]
  KEY idx_run_quota (compute_target_id, project_id, state),    -- quota SUM(gpus) [new]
  KEY idx_run_template (project_id, template_id, created_at),  -- templateId filter [new]
  CONSTRAINT fk_run_target FOREIGN KEY (compute_target_id) REFERENCES compute_target(id),
  CONSTRAINT chk_run_priority CHECK (priority BETWEEN 0 AND 100),
  CONSTRAINT chk_run_gpus CHECK (gpus >= 0)
);
```

```sql
-- 003 training-run-children
CREATE TABLE training_run_attempt (
  id                 BIGINT AUTO_INCREMENT PRIMARY KEY,
  run_id             BIGINT       NOT NULL,
  attempt_no         INT          NOT NULL,
  state              VARCHAR(24)  NOT NULL,                  -- SUBMITTING|RUNNING|ENDED
  executor_task_id   VARCHAR(128) NULL,                      -- K8s Job name
  started_at         DATETIME(3)  NOT NULL,
  ended_at           DATETIME(3)  NULL,
  exit_reason        VARCHAR(255) NULL,
  message            VARCHAR(1024) NULL,
  UNIQUE KEY uk_attempt (run_id, attempt_no),
  CONSTRAINT fk_attempt_run FOREIGN KEY (run_id) REFERENCES training_run(id) ON DELETE CASCADE
);

CREATE TABLE training_run_step (
  id           BIGINT AUTO_INCREMENT PRIMARY KEY,
  run_id       BIGINT       NOT NULL,
  attempt_no   INT          NOT NULL,
  step_name    VARCHAR(128) NOT NULL,
  state        VARCHAR(16)  NOT NULL,                       -- PENDING|RUNNING|DONE|FAILED|CACHED
  cache_key    CHAR(64)     NULL,
  cache_hit    TINYINT(1)   NOT NULL DEFAULT 0,
  output_uri   VARCHAR(1024) NULL,
  started_at   DATETIME(3)  NULL,
  ended_at     DATETIME(3)  NULL,
  UNIQUE KEY uk_step (run_id, attempt_no, step_name),
  CONSTRAINT fk_step_run FOREIGN KEY (run_id) REFERENCES training_run(id) ON DELETE CASCADE
);

CREATE TABLE training_run_checkpoint (
  id                BIGINT AUTO_INCREMENT PRIMARY KEY,
  checkpoint_key    VARCHAR(64)   NOT NULL UNIQUE,           -- "ck-002" (contract checkpointId) [new]
  run_id            BIGINT        NOT NULL,
  attempt_no        INT           NOT NULL,                  -- [new]
  global_step       BIGINT        NOT NULL,
  epoch             INT           NULL,
  uri               VARCHAR(1024) NOT NULL,
  manifest_sha256   CHAR(64)      NULL,
  size_bytes        BIGINT        NULL,
  metrics           JSON          NULL,
  is_best           TINYINT(1)    NOT NULL DEFAULT 0,
  valid             TINYINT(1)    NOT NULL DEFAULT 1,        -- manifest validated [new]
  deleted_at        DATETIME(3)   NULL,                      -- retention job marker
  created_at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY uk_ckpt_step (run_id, global_step, attempt_no),
  KEY idx_ckpt_run (run_id, global_step),
  CONSTRAINT fk_ckpt_run FOREIGN KEY (run_id) REFERENCES training_run(id) ON DELETE CASCADE
);

CREATE TABLE training_run_metric (
  id           BIGINT AUTO_INCREMENT PRIMARY KEY,
  run_id       BIGINT        NOT NULL,
  attempt_no   INT           NOT NULL,                      -- [new] metrics repeat after resume
  name         VARCHAR(128)  NOT NULL,
  global_step  BIGINT        NOT NULL,
  value        DOUBLE        NOT NULL,
  ts           DATETIME(3)   NOT NULL,
  UNIQUE KEY uk_metric_point (run_id, attempt_no, name, global_step),   -- idempotent batch insert [new]
  KEY idx_metric_series (run_id, name, global_step)
);
```

```sql
-- 004 events and idempotency
CREATE TABLE training_run_event (
  id               BIGINT AUTO_INCREMENT PRIMARY KEY,
  run_id           BIGINT       NOT NULL,
  seq              BIGINT       NOT NULL,                    -- per-run, gap-free (monitoring events API)
  type             VARCHAR(32)  NOT NULL,                    -- STATE_CHANGED|METRIC|CHECKPOINT_SAVED|...
  name             VARCHAR(128) NULL,
  state            VARCHAR(24)  NULL,
  value            DOUBLE       NULL,
  payload          JSON         NULL,
  idempotency_key  VARCHAR(128) NULL,                        -- from executor/SDK envelope
  ts               DATETIME(3)  NOT NULL,
  UNIQUE KEY uk_event_seq (run_id, seq),
  UNIQUE KEY uk_event_idem (run_id, idempotency_key),         -- replay-safe ingestion
  CONSTRAINT fk_event_run FOREIGN KEY (run_id) REFERENCES training_run(id) ON DELETE CASCADE
);

CREATE TABLE training_idempotency (
  id               BIGINT AUTO_INCREMENT PRIMARY KEY,
  principal        VARCHAR(128) NOT NULL,
  scope            VARCHAR(96)  NOT NULL,                    -- e.g. "POST:/runs", "stop:<runUuid>"
  idem_key         VARCHAR(128) NOT NULL,
  request_hash     CHAR(64)     NOT NULL,                    -- same key + different body => 422
  response_status  SMALLINT     NULL,
  response_body   JSON          NULL,
  resource_uuid    CHAR(36)     NULL,
  created_at       DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  expires_at       DATETIME(3)  NOT NULL,
  UNIQUE KEY uk_idem (principal, scope, idem_key),
  KEY idx_idem_expiry (expires_at)
);

CREATE TABLE training_internal_token (
  id          BIGINT AUTO_INCREMENT PRIMARY KEY,
  run_id      BIGINT       NOT NULL,
  attempt_no  INT          NOT NULL,
  token_hash  CHAR(64)     NOT NULL,                        -- SHA-256 of 256-bit random token
  revoked_at  DATETIME(3)  NULL,
  created_at  DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY uk_token_hash (token_hash),
  CONSTRAINT fk_token_run FOREIGN KEY (run_id) REFERENCES training_run(id) ON DELETE CASCADE
);
```

```sql
-- 005 cache and lineage (phase 7, not needed for UI contract)
CREATE TABLE training_step_cache (
  cache_key     CHAR(64)     NOT NULL PRIMARY KEY,
  project_id    BIGINT       NOT NULL,
  output_uri    VARCHAR(1024) NOT NULL,
  producer_run_id BIGINT     NOT NULL,
  size_bytes    BIGINT       NULL,
  last_hit_at   DATETIME(3)  NULL,
  KEY idx_cache_project (project_id)
);

CREATE TABLE training_lineage_node (
  id          BIGINT AUTO_INCREMENT PRIMARY KEY,
  kind        VARCHAR(16)  NOT NULL,                        -- DATASET|CODE|IMAGE|CONFIG|RUN|CHECKPOINT|EVALUATION|MODEL
  ref         VARCHAR(255) NOT NULL,
  attributes  JSON         NULL,
  UNIQUE KEY uk_lineage_node (kind, ref)                     -- de-duplicated per design
);

CREATE TABLE training_lineage_edge (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  from_node_id  BIGINT      NOT NULL,
  to_node_id    BIGINT      NOT NULL,
  relation      VARCHAR(16) NOT NULL,                       -- USED|PRODUCED|DERIVED_FROM|EVALUATED
  UNIQUE KEY uk_lineage_edge (from_node_id, to_node_id, relation),
  KEY idx_lineage_to (to_node_id),
  CONSTRAINT fk_edge_from FOREIGN KEY (from_node_id) REFERENCES training_lineage_node(id),
  CONSTRAINT fk_edge_to FOREIGN KEY (to_node_id) REFERENCES training_lineage_node(id)
);
```

`006-training-seed-dev.xml` (context `dev` only) seeds one template, one `K8S_GPU` target with a placeholder `executor_url`, and one quota row per dev project. Seed SQL is in §11.

---

## 5. Run state machine

Single class `RunStateMachine` (domain layer). Every state write goes through `RunStateMachine.transition(run, to, reason)`, which validates the edge and then saves with `@Version` (`row_version`). Illegal transitions throw `IllegalRunTransitionException` (mapped to 409 `STATE_CONFLICT`).

| From | To | Trigger | Notes |
|---|---|---|---|
| (new) | QUEUED | submit | `queued_at = now()` |
| QUEUED | ADMITTED | admission (quota and free GPUs OK) | `admitted_at`; `current_attempt += 1`; attempt row `SUBMITTING` |
| QUEUED | CANCELLED | stop | |
| ADMITTED | RUNNING | executor reports `RUNNING` | `started_at`; attempt → `RUNNING` |
| ADMITTED | QUEUED | executor submit failed (retryable) | keeps `queued_at`; breaker records failure |
| ADMITTED | FAILED | executor rejected request permanently (4xx other than 409) | `failure_reason` |
| ADMITTED | CANCELLED | stop | |
| RUNNING | EVALUATING | trainer finished (SDK event) | diagram state; see D3 |
| RUNNING | SUCCEEDED | executor `SUCCEEDED` and no evaluation gates configured | |
| RUNNING | RETRYING | retryable failure and `current_attempt < max_attempts` | attempt → `ENDED`; `next_retry_at = now + backoff[n]` |
| RUNNING | FAILED | permanent failure (exit 42) or attempts exhausted | |
| RUNNING | CANCELLED | stop | |
| EVALUATING | SUCCEEDED | all gates pass | |
| EVALUATING | NEEDS_REVIEW | a gate fails (exit 43) | |
| EVALUATING | RETRYING / FAILED | retryable / permanent failure during evaluation | |
| EVALUATING | CANCELLED | stop | |
| RETRYING | QUEUED | `next_retry_at` reached | keeps `queued_at` (same queue place) |
| RETRYING | CANCELLED | stop | |
| NEEDS_REVIEW | SUCCEEDED | user with `training:admin` approves | promotion allowed here |
| NEEDS_REVIEW | CANCELLED | stop | |
| FAILED | QUEUED | owner resume from checkpoint (`POST /resume`) | **new edge** (not in diagram) |
| CANCELLED | QUEUED | owner resume from checkpoint | **new edge** (not in diagram) |
| SUCCEEDED | — | terminal | |

Terminal states: `SUCCEEDED`, `FAILED`, `CANCELLED` (resume re-opens `FAILED` and `CANCELLED`). Stop is allowed from every open state.

**Retry budget**: `max_attempts` comes from `retry_policy.maxAttempts` at submit time. Backoff uses `retry_policy.backoffSeconds[min(attempt-1, len-1)]`.

**Executor-to-ICIP state map** (executor reports facts, ICIP decides):

| Executor state (contract v1) | ICIP transition |
|---|---|
| `PENDING` (Unschedulable) | stay ADMITTED (`reason=Unschedulable` in attempt message) |
| `PREPARING` (init container) | stay ADMITTED |
| `RUNNING` | ADMITTED → RUNNING |
| `SUCCEEDED` | RUNNING → EVALUATING or SUCCEEDED (per template gates) |
| `FAILED_PERMANENT` (exit 42) | → FAILED |
| `FAILED_RETRYABLE` (OOM, node lost, eviction) | → RETRYING or FAILED (if exhausted) |
| `CANCELLED` | → CANCELLED |

---

## 6. Admission, quota and queue

`AdmissionService.runOnce(targetId)` executes every 5 s per target (`@Scheduled(fixedDelayString = "${essedum.training.admission.interval:5000}")`). It:

1. Acquires `GET_LOCK('training:admit:<targetId>', 0)` on a **dedicated connection held for the whole pass**. `GET_LOCK` is session-scoped; using a pooled connection per statement would silently lose the lock. If the lock is not obtained, skip the pass.
2. Reads capacity: `free = executorClient.capacity(target).freeGpus` (cached 30 s). If unreachable, treat `free = 0` for this pass and do not fail runs.
3. Loads used GPUs per project on the target in one query:

```sql
SELECT project_id, COALESCE(SUM(gpus),0) AS used
FROM training_run
WHERE compute_target_id = ? AND state IN ('ADMITTED','RUNNING','EVALUATING')
GROUP BY project_id;
```

4. Loads candidates in admission order (uses `idx_run_queue`):

```sql
SELECT id, run_uuid, project_id, gpus, priority, queued_at, row_version
FROM training_run
WHERE compute_target_id = ? AND state = 'QUEUED' AND (next_retry_at IS NULL OR next_retry_at <= NOW(3))
ORDER BY priority DESC, queued_at ASC
LIMIT 200;
```

5. For each candidate (in memory, same rules as the design):
   - `if used[p] + need > quota[p].maxConcurrentGpus → continue` (skip; do not block others)
   - `if need > free → break` (head-of-line; keeps large jobs from starving)
   - otherwise transition QUEUED → ADMITTED with `UPDATE … WHERE id=? AND row_version=?` (optimistic lock). On 0 rows updated, skip (another writer changed it). Then `used[p] += need; free -= need`.
6. After the DB commit, call the executor (`submit`, §7). If the call fails, compensate in a new transaction: ADMITTED → QUEUED, keeping `queued_at`, and record the breaker failure.
7. Release the lock in `finally`.

**Queue position** (for `POST /runs` and `GET /runs`): position = 1 + number of QUEUED runs on the target that (a) would fit their project quota and (b) precede the run in admission order. Computed on read; not stored.

**Quota rules**

- A run whose `gpus > maxConcurrentGpus` for its project is rejected at submit with `409 QUOTA_EXCEEDED` (the only case that rejects).
- No quota row → `422`/`400` with `fieldErrors.computeTargetId: ["no GPU quota configured"]` (UI also blocks this client-side).
- `gpus = 0` is CPU-only and bypasses GPU accounting but still follows the queue.

**Priority** (D8): values outside 0–100 → 400 `fieldErrors.priority`. Values above `priority_ceiling` → clamped, and the effective value is returned in the submit response (`"priority": 80`). The contract's response shape gains one field.

---

## 7. Python executor integration (how Java calls Python)

### 7.1 Architecture of the call path

```
Angular UI ──REST──► API Gateway ──► ICIP (Java, TrainingRunController)
                                       │  RunService (writes QUEUED)
                                       │  AdmissionScheduler (every 5 s, DB lock)
                                       ▼
                               ExecutorClient (Java, WebClient)
                                       │  HTTPS + service token (client-credentials)
                                       ▼
            Python training executor (FastAPI/Flask, one per compute target)
                 ├─ K8s GPU executor (py-job-k8s-training-executer; NEW)
                 └─ cloud adapters (py-job-sagemaker/vertex/azure; adapt to contract v1)
                                       │
                                       ▼
                        Kubernetes Job / cloud training job ──► pod runs essedum-train SDK
                                                                  │ callbacks
                                                                  ▼
                              ICIP /api/aip/training/internal/runs/{runUuid}/events
```

The executor is a **thin adapter**: it creates/queries/deletes training jobs and reports facts. ICIP is the only writer of run state. The pod posts events back to ICIP using a per-attempt token.

### 7.2 Contract v1 (Python side) and Java callers

| Method + path | Java caller | Request (Java → Python) | Response (Python → Java) | Java timeout / retry |
|---|---|---|---|---|
| `POST /training/runs` | `ExecutorClient.submit(target, attemptCtx)` | `{runId, attempt, image, entrypoint, params, resources, inputUri, resumeUri, callbackUrl, callbackToken}` header `Idempotency-Key: <runUuid>:<attempt>` | `200/202 {taskId}` (taskId = Job name). A repeat call with the same key returns the existing `taskId` (no duplicate Job). | connect 3 s, read 15 s; **retry** 2× with jitter (safe because of the key) |
| `GET /training/runs/{taskId}/status` | `ExecutorClient.status(target, taskId)` | — | `{state, podPhase, reason, exitCode, startedAt, finishedAt}` | read 5 s; retry 2× |
| `POST /training/runs/{taskId}/stop` | `ExecutorClient.stop(target, taskId)` | — | `202`; `404` treated as success (already gone) | read 10 s; retry 3× (idempotent) |
| `GET /training/runs/{taskId}/logs?follow&tail` | `RunLogService.tail(...)` (chunked) | query params | text/plain or NDJSON chunks | read 30 s; streaming, no retry; relay via WebSocket or REST proxy |
| `GET /capacity` | `ExecutorClient.capacity(target)` | — | `{pools:[{gpuType, allocatable, inUse}]}` → `freeGpus` | read 3 s; cached 30 s |
| `GET /health` | `ComputeTargetHealthJob` | — | `{k8s:"ok", storage:"ok"}` | read 3 s; every 5 min |

Error handling on the Java side:

| Executor response | Java action |
|---|---|
| `2xx` | use body |
| `400/422` | permanent: run → FAILED, `failure_reason` = executor `detail` (truncated 1 KB) |
| `404` on status | run is reconciled (§7.4) |
| `404` on stop | treat as cancelled |
| `409` on submit | duplicate key: read `taskId` from body if present, else reconcile |
| `429` / `5xx` / timeout / connection reset | transient: count against the target's breaker; submit → QUEUED; status → keep state and retry on next poll |

### 7.3 Client implementation rules

- One `WebClient` bean (`trainingExecutorWebClient`) with connect/read timeouts, a connection pool, and **no** shared default headers that leak tokens to other hosts.
- `executor_url` is validated with `SsrfProtectionUtil.safeUrl(url, allowedHosts)` when a target is created and again before each call.
- Service token: client-credentials from Keycloak, audience `essedum-training-executor`, cached until 60 s before expiry (sent as `Authorization: Bearer`). The token is never written to logs or to `training_run`.
- Circuit breaker per target (Resilience4j, `failureRateThreshold=50`, `slidingWindow=20`, `waitDurationInOpenState=60s`). Three open-circuit minutes mark the target `DEGRADED` (design rule).
- Metrics: `essedum_training_executor_calls_total{target,op,outcome}`, latency timer per op.
- Log lines always include `run_uuid`, `attempt`, `task_id`.

Illustrative interface (for review, not written to the repo):

```java
public interface ExecutorClient {
    SubmitResult submit(ComputeTarget target, AttemptContext ctx);          // idempotent by key
    ExecutorStatus status(ComputeTarget target, String taskId);
    void stop(ComputeTarget target, String taskId);                          // 404 = success
    Capacity capacity(ComputeTarget target);
    Flux<String> logs(ComputeTarget target, String taskId, int tail, boolean follow);
}
```

Implementations: `K8sGpuExecutorClient` (contract v1 over WebClient) and `CloudExecutorClient` (same paths via each cloud executor's adapter, phase 6+). Selection by `compute_target.type` in `ExecutorRegistry`.

### 7.4 Reconciliation (Java side)

`ReconcilerService` runs every 60 s (`@Scheduled`, guarded by advisory lock):

- Runs in ADMITTED or RUNNING with no status update for `stale-after` (5 min) → call `status()`.
  - Executor `404` → treat as `FAILED_RETRYABLE`.
  - Executor state differs → apply via `RunStateMachine`.
- Executor unreachable for 15 min → target `UNREACHABLE`; runs are **held**, not failed.
- Executor jobs for terminal runs (from executor list, if provided) → stop them.

### 7.5 How the pod calls back into ICIP

- Endpoint: `POST /api/aip/training/internal/runs/{runUuid}/events` (not behind the user JWT; see §8).
- Header: `Authorization: Bearer <per-attempt token>` (256-bit random, stored as SHA-256 in `training_internal_token`, revoked when the attempt ends).
- Envelope from the design (`type`, `runId`, `attempt`, `ts`, `idempotencyKey`, `payload`).
- `RunEventIngestor`: verifies token → `attempt` matches the current attempt → inserts into `training_run_event` with `INSERT … ON DUPLICATE KEY` on `(run_id, idempotency_key)` → assigns `seq` by `UPDATE training_run SET last_event_seq = last_event_seq + 1` in the same transaction → applies side effects (metrics batch of 500, checkpoint row, state change) → publishes STOMP messages after commit.

---

## 8. Security

| Concern | Design | Recommendation |
|---|---|---|
| User endpoints | `@PreAuthorize("hasAuthority('training:run')")` etc. | Keep `@PreAuthorize` **and** add matching URL rules in `CustomAuthorizationManager` (`/api/aip/training/**`). The manager currently requires `projectId` header and a mapped role for non-GET requests; training POSTs will rely on that. Confirm with USM which roles carry `training:*` (§10.3). |
| Project scoping | "every query scoped by project_id" | Every repository method takes `projectId`; `findByRunUuidAndProjectId`; 404 (not 403) for other projects' runs to avoid leaking existence. |
| Stop/resume | owner or `training:admin` (stop), owner (resume) | Enforce in `RunService` with the run's `created_by` against the JWT subject. |
| Internal endpoints | "service token only" for `/internal/…`; per-run token for events | Two filters: `/internal/**` executor-facing (service token) and `/internal/runs/**/events` (per-run token). Both excluded from user JWT. Add explicit allow rules in the authorization manager. |
| STOMP topics | not specified | Add a `ChannelInterceptor` on `clientInboundChannel` that accepts `SUBSCRIBE` to `/topic/training/runs/{runUuid}` only when the user can read that run (checked against `projectId` in the token). Without this, any authenticated client could subscribe to any run. |
| Secrets | `credential_ref` resolved at submit | Resolve in `ExecutorClient` from the platform secret store; never persisted in `training_run` or logs. |
| Validation | design: networknt validator | Validate `params` against `param_schema`; validate `resources` (K8s quantity regex), `memory`, `cpu`, `displayName` (max 128, `^[\w .-]*$`), `dataset.version` (must exist in dataset service). |
| SQL | JPA/JDBC with bind parameters | No string concatenation in any query. Sort columns are whitelisted. |
| Hard-coded token | not mentioned | The gateway YAML contains a literal service token (see §2). Move to env/secret store; rotate. Not changed in this plan. |

---

## 9. API Gateway change (additive)

Add one route next to the other ICIP routes (`sv/api-gateway/src/main/resources/application.yml`):

```yaml
        - id: icip-training
          uri: ${ICIP_SERVICE_URL:http://localhost:8082}
          predicates:
            - Path=/api/aip/training/**
```

Route order does not matter here because no earlier route matches `/api/aip/training/**`. Verify after deploy with `curl -H "Authorization: Bearer …" https://<host>/api/aip/training/templates`.

---

## 10. Dependencies, configuration and permissions

### 10.1 Maven (`sv/icip-service/pom.xml`)

Add (versions managed by the root BOM where possible; otherwise pin to the Spring Boot version in use):

| Artifact | Why |
|---|---|
| `io.github.resilience4j:resilience4j-spring-boot3` (version aligned to the Spring Boot BOM) | per-target circuit breaker and retry |
| `com.networknt:json-schema-validator` | validate `params` against `param_schema` (draft 2020-12) |
| `org.testcontainers:mysql`, `org.testcontainers:junit-jupiter` (test scope) | integration tests |
| `org.wiremock:wiremock-standalone` (test scope) | executor contract stub |

`liquibase-core` is already available from the root POM.

### 10.2 Configuration (`application.yml` under `essedum.training`)

```yaml
essedum:
  training:
    liquibase:
      enabled: false                # set true in environments that run the training changelog
    admission:
      interval: 5000ms
      batch-size: 200
    reconciler:
      interval: 60000ms
      stale-after: 5m
      unreachable-after: 15m
    poller:
      interval: 10000ms
    checkpoint:
      keep-last: 3
    executor:
      connect-timeout: 3s
      read-timeout: 15s
      allowed-hosts: ${TRAINING_EXECUTOR_ALLOWED_HOSTS:}
    callback:
      base-url: ${TRAINING_CALLBACK_BASE_URL:http://icip-service:8082/api/aip/training/internal/runs}
    idempotency:
      ttl: 24h
```

### 10.3 Permissions (USM)

Required strings (confirm with USM owner, open question O3): `training:run`, `training:admin`, `capacity:admin`. They must appear in the `getPermission('cip')` response. The seed script must be written against the USM permission and role tables; **those table names were not inspected in this review**, so the seed is a placeholder in §11.

---

## 11. Scripts to execute

All commands are run from the repository root unless noted. Nothing here has been executed.

### 11.1 Build and unit tests (Java)

```bash
# from sv/
mvn -pl icip-service -am clean install -DskipTests      # compile everything ICIP depends on
mvn -pl icip-service test -Dtest='com.lfn.icip.training.**'   # training unit tests only
mvn -pl icip-service verify -Dit.test='com.lfn.icip.training.**'  # integration tests (Testcontainers; needs Docker)
```

Existing tests should be run before and after the change to prove no regression:

```bash
mvn -pl icip-service test
```

### 11.2 Database

**Option A — Liquibase (preferred, dev/test first):**

```bash
# enable only in the target environment
export ESSEDUM_TRAINING_LIQUIBASE_ENABLED=true
# then start icip-service once; the dedicated changelog runs and logs each changeset
```

**Option B — DBA script (production):**

```bash
# generate the SQL that Liquibase would run (review it first)
mvn -pl icip-service liquibase:updateSQL -Dliquibase.changeLogFile=db/changelog/training/db.changelog-training-master.xml -Dliquibase.url="jdbc:mysql://<host>:3306/essedum_coredb" -Dliquibase.username=<user> -Dliquibase.password=<secret> -Dliquibase.databaseChangeLogTableName=training_databasechangelog > training-schema.sql
# apply in a change window
mysql -h <host> -u <user> -p essedum_coredb < training-schema.sql
```

> `liquibase:updateSQL` needs the Liquibase Maven plugin in the build. If it is not configured, run `liquibase --changelog-file=… updateSQL` with the Liquibase CLI. Do not use `-Dliquibase.password` on shared shells; use an environment variable or a secret file.

**Rollback**: each changeset has a `rollback` block; use `liquibase rollbackCount 6` (training changesets only, because the training changelog table is separate).

### 11.3 Seed (dev only, `context=dev`)

```sql
-- compute target: a placeholder executor (replace URL in each environment)
INSERT INTO compute_target (name, type, executor_url, config, status, enabled)
VALUES ('k8s-gpu-pool-b', 'K8S_GPU', 'http://py-job-k8s-training-executer:5010',
        JSON_OBJECT('gpuTypes', JSON_ARRAY('NVIDIA_A100','NVIDIA_H100')), 'HEALTHY', 1);

-- quota for dev project 42 on target 1
INSERT INTO gpu_quota (project_id, compute_target_id, max_concurrent_gpus, priority_ceiling)
VALUES (42, 1, 4, 80);

-- template (image pinned by digest in production)
INSERT INTO training_template
  (template_key, name, version, framework, image, entrypoint, description, tags, enabled,
   param_schema, default_resources, retry_policy, project_id, created_by)
VALUES ('hf-text-finetune', 'Hugging Face Text Fine-Tune', 3, 'HF',
        'essedum/train-hf:1.0', 'python -m essedum_train.run',
        'Fine-tune a transformer for text classification.', JSON_ARRAY('nlp'), 1,
        JSON_OBJECT('type','object','required',JSON_ARRAY('epochs','optimizer'),
          'properties', JSON_OBJECT(
            'epochs', JSON_OBJECT('type','integer','title','Epochs','default',3,'minimum',1,'maximum',100),
            'optimizer', JSON_OBJECT('type','string','enum',JSON_ARRAY('adam','sgd'),
                                     'enumNames',JSON_ARRAY('Adam','SGD'),'default','adam'))),
        JSON_OBJECT('gpus',1,'gpuType','NVIDIA_A100','cpu','8','memory','32Gi'),
        JSON_OBJECT('maxAttempts',3,'backoffSeconds',JSON_ARRAY(60,300,900)),
        0, 'seed');
```

Permission seed (USM, placeholder — replace with the real USM tables after inspection):

```sql
-- TODO(USM owner): insert permissions training:run, training:admin, capacity:admin
-- and map them to the existing ML-engineer / admin roles for the dev project.
```

### 11.4 Gateway

Apply the route in §9, then restart the API Gateway:

```bash
cd sv/api-gateway && mvn -DskipTests package
```

### 11.5 Local end-to-end (once the Python executor exists)

```bash
# MySQL + MinIO for integration
docker compose -f docker/docker-compose.yml up -d mysql minio
# executor stub or real executor on :5010
docker compose -f docker/docker-compose.yml up -d py-job-k8s-training-executer
# ICIP
cd sv/icip-service && mvn spring-boot:run -Dspring-boot.run.profiles=mysql
```

For a laptop without GPUs, the executor flag `CPU_ONLY=true` drops GPU limits (design §Deployment).

### 11.6 Frontend contract check (QA)

```bash
# after ICIP is running: contract smoke test (curl with a valid token and project header)
curl -s -H "Authorization: Bearer $TOKEN" -H "projectId: 42" "$BASE/api/aip/training/templates"
curl -s -H "Authorization: Bearer $TOKEN" -H "projectId: 42" "$BASE/api/aip/training/quotas?projectId=42"
```

---

## 12. Implementation layout (package `com.lfn.icip.training`)

| Layer | Classes | Notes |
|---|---|---|
| `config` | `TrainingProperties`, `TrainingLiquibaseConfig`, `TrainingExecutorConfig` (WebClient, breaker), `TrainingSchedulingConfig` | Liquibase bean runs only when enabled |
| `domain` | `TrainingRun`, `TrainingTemplate`, `ComputeTarget`, `GpuQuota`, `TrainingRunAttempt`, `TrainingRunStep`, `TrainingRunCheckpoint`, `TrainingRunMetric`, `TrainingRunEvent`, `TrainingIdempotency`, `RunState` (enum), `RunStateMachine`, `IllegalRunTransitionException` | JPA entities with `@Version` on `TrainingRun` |
| `repository` | Spring Data JPA for CRUD; `JdbcTemplate` for admission queries and metric batch insert | Hot paths avoid JPA N+1 |
| `service` | `TemplateService`, `TargetService`, `QuotaService`, `RunService`, `AdmissionService`, `RunStatusPoller`, `ReconcilerService`, `RunEventIngestor`, `CheckpointService`, `MetricService`, `IdempotencyService`, `RunWebSocketPublisher`, `TargetHealthService` | Services are small and table-driven tested |
| `executor` | `ExecutorClient`, `K8sGpuExecutorClient`, `ExecutorRegistry`, `ExecutorProtocolException` | Contract v1 only |
| `web` | `TemplateController`, `RunController`, `TargetController`, `QuotaController`, `QueueController`, `RunEventController` (internal), `DeploymentAliasController` (only if D1 = yes) | Method security on each handler |
| `dto` | Java records for requests and responses, `RunView`, `RunDetailView`, `TargetView` (safe), `TargetAdminView` | `TargetView` never includes `executorUrl` or `credentialRef` |
| `exception` | `TrainingExceptionHandler` (`@RestControllerAdvice(basePackages = "com.lfn.icip.training")`), `TrainingProblem` | Scoped by package so existing `GlobalControllerExceptionHandler` is unchanged |
| `scheduling` | `@Scheduled` jobs guarded by `GET_LOCK` | Does not use the existing Quartz scheduler (D5) |

**Why this layout does not affect existing logic**

- New package only; no existing class is modified except by additive config.
- `TrainingExceptionHandler` is scoped to `com.lfn.icip.training`, so the existing handlers keep their behaviour.
- New tables only; no existing table is altered.
- New routes and paths only; no existing path changes meaning.
- Scheduling uses Spring `@Scheduled`, not the existing Quartz scheduler, so existing Quartz jobs are unaffected.
- The `training:*` URL rules are additive in `CustomAuthorizationManager`.

---

## 13. Observability

- Metrics (Micrometer, already in POM): `essedum_training_runs_total{state,target,template}`, `essedum_training_queue_depth{target,project}`, `essedum_training_queue_wait_seconds{target}`, `essedum_training_gpus_in_use{target,project,gpu_type}`, `essedum_training_attempts_total{reason}`, `essedum_training_executor_calls_total{target,op,outcome}`.
- Logs: JSON fields `run_uuid`, `attempt`, `step`, `task_id`. No tokens, no `credential_ref`.
- Health: `/actuator/health` includes a training component that reports executor breaker states.

---

## 14. Testing plan

| Level | What | Tools |
|---|---|---|
| Unit | State machine: every allowed edge and every forbidden edge (table-driven). Admission ordering, quota skip vs. capacity break, queue position, priority clamp. Idempotency hash. | JUnit 5, Mockito |
| Unit | Validation: `params` against schema, `resources` quantities, `displayName`, `dataset.version`. | JUnit 5, networknt |
| Contract | Each `ExecutorClient` op against a WireMock stub generated from the contract v1 spec; timeouts, 404/409/5xx mapping, breaker behaviour. | WireMock |
| Contract | UI contract: every example in `mtaas-ui-api-contract 1.md` as a controller test (shape, field names, problem+json). | MockMvc |
| Integration | Schema migration; submit → admit → RUNNING → SUCCEEDED with a fake executor; concurrency of two ICIP replicas (only one admits per target). | Testcontainers MySQL |
| Integration | Event ingestion: replay the same event 3× → one row; sequence gap-free; token revoked after attempt. | Testcontainers MySQL |
| System (later) | kind cluster with a fake `nvidia.com/gpu`; pod-kill recovery; resume from latest checkpoint. | kind, Chaos |
| Security | Cross-project access returns 404; unauthenticated internal call returns 401; STOMP subscribe to another project's run is refused. | MockMvc, STOMP test client |

**Definition of done for each phase:** existing `mvn -pl icip-service test` still green; new tests green; OpenAPI/contract examples verified; no change to existing controllers' responses.

---

## 15. Phased delivery plan

| Phase | Scope | Depends on |
|---|---|---|
| 0 | Decisions D1–D8, gateway route, permission names, USM roles | Owners |
| 1 | Schema (001–003), templates, targets, quotas, runs submit/list/detail, queue (own project + aggregates), problem+json, idempotency | 0 |
| 2 | State machine, admission scheduler, executor client (WireMock), status poller, breaker | 1 |
| 3 | Internal events, token auth, metrics batch, checkpoints, STOMP publisher and subscription auth | 2 |
| 4 | Stop, resume (new attempt from checkpoint), retry/backoff, reconciler | 3 |
| 5 | Monitoring contract endpoints (events, metrics, checkpoints, deployments alias) | D1 decided |
| 6 | Python executor (`py-job-k8s-training-executer`) and cloud adapters to contract v1 | Python team |
| 7 | Lineage graph, evaluation gates, promotion to model registry, registration retry | Model registry owners |

---

## 16. Python executor work (outside this repo's ICIP code)

Owned by the Python team, listed here so the Java contract is complete:

- `py-job-k8s-training-executer` (Flask, Swagger, `conf/conf.ini`, like `py-job-executer/`): contract v1 endpoints, Job spec from the design, status mapping, node informer for `/capacity`, reconciliation (every 60 s), `Idempotency-Key` handling (deterministic Job name `tr-<uuidprefix>-<attempt>`, `409` returns the existing Job), `CPU_ONLY` flag.
- Adapters for SageMaker, Vertex and Azure `executor` services to the same v1 paths, delegating to the existing `/api/service/v1/pipelines/training/*` code.
- `essedum-train` SDK (checkpoints, metrics, callbacks, exit codes 0/42/43/other).
- OpenAPI spec for contract v1 (used by Schemathesis and by the Java WireMock stubs).

---

## 17. Decisions and open questions (blocking items marked)

| ID | Question | Recommendation | Blocks |
|---|---|---|---|
| **D1** | Is "deployment" in the monitoring contract the same as a training run? The socket is `builder-service`. | Confirm with owners. If **no**, keep monitoring item 1 in builder service and do not build deployment endpoints in ICIP. If **yes**, add `DeploymentAliasController` that maps `deploymentId` ⇄ `run_uuid`. | §3.3, phase 5 |
| **D2** | Error format: RFC 7807 (UI) vs `{status, code, detail, retryable}` (monitoring). | RFC 7807 everywhere, with `code` and `retryable` as extension members. | all APIs |
| **D3** | `EVALUATING` (design) is not in the UI state list; monitoring uses `STOPPING`, `DEPLOYING`, `COMPLETED`, `SUCCESS`. | Add `EVALUATING` to the UI. Expose `STOPPING` only as the 202 body of stop (not as a stored state). Map `DEPLOYING` to `QUEUED`/`ADMITTED` in the response. | UI and phase 1 |
| **D4** | `/queue` leaks other projects' runs. | Return caller's project rows plus aggregates (`queuedRuns`, `projectUsedGpus`, `positionForPriority`). Tell the UI team. | phase 1 |
| **D5** | Scheduling: design says Quartz; Quartz is shared and memory-store. | Spring `@Scheduled` + `GET_LOCK`. | phase 2 |
| **D6** | GPU type naming: design uses `NVIDIA_A100`; UI sends `A100`. | Accept both on input, store and return canonical `NVIDIA_A100`. Confirm with UI. | phase 1 |
| **D7** | `displayName`: store or ignore? | Store (`display_name`, max 128). | phase 1 |
| **D8** | Priority above ceiling: clamp or reject? | Reject values outside 0–100 (400). Clamp above ceiling and return the effective `priority`. | phase 1 |
| O1 | Template `paramSchema` limited to flat subset? | Yes; validate at template creation. | phase 1 |
| O2 | Dataset versions endpoint? | Out of this scope; dataset team. | UI wizard only |
| O3 | Confirm permission strings reach `getPermission('cip')`. | Confirm with USM. | phase 1 |
| O4 | `training_run.gpus` denormalisation and `EVALUATING` counted in quota usage. | Yes, count `EVALUATING` (pods still hold GPUs). | phase 2 |
| O5 | Which DataSource bean holds `essedum_coredb` for Liquibase? | Confirm in config classes before phase 1. | phase 1 |
| O6 | Gateway route for `/api/aip/training/**`. | Add (§9). | phase 1 (blocking for UI) |
| O7 | Hard-coded service token in gateway YAML. | Move to secret store; rotate. | security, independent |

---

## 18. Summary report

**What was reviewed:** both design documents (identical content), the UI contract, the monitoring contract, and the ICIP, gateway, executor and POM code paths listed in §2.

**What is proposed:** a new `com.lfn.icip.training` package in `icip-service` with the schema, state machine, admission scheduler, quota rules, Python executor client, event ingestion, WebSocket publishing, retries/resume, reconciliation and integration tests. One additive gateway route. Additive POM dependencies. Permission strings in USM.

**Key risks:**

1. The design's gateway assumption is wrong (no `/api/aip/training` route).
2. The monitoring contract describes a different flow (builder-service, deployments) with extra states. Blocks monitoring items 1–3, 7–9 until D1/D3 are settled.
3. Executor contract v1 does not exist yet in Python. ICIP work can proceed against WireMock, but end-to-end testing cannot start until the executor exists.
4. Security: STOMP subscriptions need authorization; the internal event endpoint needs per-run tokens; the gateway contains a hard-coded token.
5. Liquibase is disabled in the MySQL profile; the training changelog needs its own switch.

**What did not happen:** no source code, configuration, POM, gateway or database file was changed. The only file written is this document. The scripts in §11 were drafted, not executed. The USM permission tables and the datasource bean name were not inspected and are marked as placeholders.

**Immediate next steps:**

1. Owners decide D1–D8 (§17).
2. Approve gateway route (§9) and USM permission names (§10.3).
3. Start phase 1 after approval, with table-driven state-machine tests first.

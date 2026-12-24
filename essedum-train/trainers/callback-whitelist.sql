-- Lets training pods post their events (metrics, checkpoints, lineage, evaluation) to ICIP. Safe to re-run.
--
-- Symptom without it: the pod log is full of "[essedum-train] event METRIC rejected with 403; not retried", the run
-- shows no metrics or checkpoints in the UI, and the state can lag behind what the pod is doing.
--
-- Cause: changeset training-010 (changelog/training/010-training-internal-callback-whitelist.xml) never ran on this
-- database. master.xml includes training-master.xml only with context="fresh", i.e. on a brand-new database.
--
-- Why whitelisting is safe: pods have no user login, so this one path skips the JWT check. It is protected by the
-- per-run X-Run-Token (RunEventIngestor, constant-time hash compare), and the API gateway's icip-training route is an
-- allow-list that does not expose /training/internal/**. ICIP reloads this table every 10 s: no restart is needed.
--
-- Run against essedum_coredb (the database that holds usm_permission_api).

USE essedum_coredb;

-- 1. The permission the row hangs off. Normally 1. If it is 0 the INSERT below falls back to any 'cip' permission:
--    the row is whitelisted (permitAll), so the permission it is linked to does not grant anything.
SELECT COUNT(*) AS training_run_permission_rows FROM usm_permissions WHERE module = 'cip' AND permission = 'training:run';

-- 2. The whitelist row
INSERT INTO usm_permission_api (api, TYPE, is_whitelisted, DESCRIPTION, permission_id)
SELECT '/api/aip/training/internal/runs/.*/events', 'POST', 1, 'MTaaS pod callback (per-run token)', p.id
FROM usm_permissions p
WHERE p.module = 'cip'
  AND NOT EXISTS (SELECT 1 FROM usm_permission_api WHERE api = '/api/aip/training/internal/runs/.*/events' AND TYPE = 'POST')
ORDER BY (p.permission = 'training:run') DESC, p.id
LIMIT 1;

-- 3. Check: exactly one row, is_whitelisted = 1
SELECT id, api, TYPE, is_whitelisted, permission_id
FROM usm_permission_api WHERE api LIKE '%training/internal%';

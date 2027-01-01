-- ============================================================================
-- RBAC / Access-management schema replication (MySQL 8 / MySQL-compatible)
-- Consolidated from sv/usm-service/src/main/resources/changelog/rbac/rbac.xml
-- (changesets rbac-1 .. rbac-43) plus the creator_id column that exists only in
-- changelog/rbac/manual-apply.sql.
--
-- Re-runnable: CREATE TABLE IF NOT EXISTS, column adds are guarded, seed inserts
-- use NOT EXISTS. Data-migration blocks (section 5) are environment-specific:
-- review them before running on a production server.
--
-- Usage: mysql -u <user> -p <target_db> < rbac_replicate_mysql.sql
-- ============================================================================

SET SQL_SAFE_UPDATES = 0;

-- Helper: add a column only if it is missing (MySQL 8 has no ADD COLUMN IF NOT EXISTS)
DROP PROCEDURE IF EXISTS rbac_add_column;
DELIMITER $$
CREATE PROCEDURE rbac_add_column(IN p_table VARCHAR(64), IN p_column VARCHAR(64), IN p_definition VARCHAR(255))
BEGIN
  IF NOT EXISTS (
      SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS
      WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = p_table AND COLUMN_NAME = p_column
  ) THEN
    SET @ddl = CONCAT('ALTER TABLE `', p_table, '` ADD COLUMN `', p_column, '` ', p_definition);
    PREPARE stmt FROM @ddl;
    EXECUTE stmt;
    DEALLOCATE PREPARE stmt;
  END IF;
END$$
DELIMITER ;

-- ============================================================================
-- 1. NEW TABLES (9)
-- ============================================================================

-- 1.1 rbac_role  (rbac-1)
CREATE TABLE IF NOT EXISTS rbac_role (
  id    INT AUTO_INCREMENT PRIMARY KEY,
  name  VARCHAR(64) NOT NULL UNIQUE,
  `rank` INT NOT NULL
);

-- 1.2 rbac_role_assignment  (rbac-2)
CREATE TABLE IF NOT EXISTS rbac_role_assignment (
  id              INT AUTO_INCREMENT PRIMARY KEY,
  user_id         INT NOT NULL,
  role_id         INT NOT NULL,
  organization_id INT NULL,          -- NULL = platform-wide
  project_id      INT NULL,          -- NULL = not project-scoped
  granted_at      DATETIME(6) NOT NULL,
  revoked_at      DATETIME(6) NULL
);

-- 1.3 rbac_asset  (rbac-3, rbac-23, rbac-32)
CREATE TABLE IF NOT EXISTS rbac_asset (
  id                 INT AUTO_INCREMENT PRIMARY KEY,
  project_id         INT NOT NULL,
  asset_type         VARCHAR(64) NOT NULL,
  name               VARCHAR(255) NOT NULL,
  scope              VARCHAR(32) NOT NULL,
  current_version_id INT NULL
);
CALL rbac_add_column('rbac_asset', 'created_by',   'INT NULL');            -- rbac-23
CALL rbac_add_column('rbac_asset', 'creator_name', 'VARCHAR(255) NULL');   -- rbac-32

-- 1.4 rbac_asset_version  (rbac-4; creator_id from manual-apply.sql only)
CREATE TABLE IF NOT EXISTS rbac_asset_version (
  id             INT AUTO_INCREMENT PRIMARY KEY,
  asset_id       INT NOT NULL,
  environment_id INT NULL,
  version_no     INT NOT NULL,
  status         VARCHAR(32) NOT NULL,
  content_digest VARCHAR(255) NULL,
  payload_ref    VARCHAR(500) NULL,
  updated_at     DATETIME(6) NOT NULL
);
-- NOT in rbac.xml. AssetVersion.java maps creator_id, so this column is required.
CALL rbac_add_column('rbac_asset_version', 'creator_id', 'INT NULL');

-- 1.5 rbac_promotion_event  (rbac-5)
CREATE TABLE IF NOT EXISTS rbac_promotion_event (
  id               INT AUTO_INCREMENT PRIMARY KEY,
  asset_version_id INT NOT NULL,
  gate             VARCHAR(32) NOT NULL,
  action           VARCHAR(32) NOT NULL,
  actor_id         INT NOT NULL,
  actor_name       VARCHAR(255) NULL,
  note             VARCHAR(1000) NULL,
  occurred_at      DATETIME(6) NOT NULL
);

-- 1.6 rbac_menu_item  (rbac-6, rbac-11, rbac-19)
CREATE TABLE IF NOT EXISTS rbac_menu_item (
  id            INT AUTO_INCREMENT PRIMARY KEY,
  parent_id     INT NULL,            -- always NULL since rbac-18 (flat menu)
  label         VARCHAR(255) NOT NULL,
  route         VARCHAR(255) NOT NULL,
  min_role_rank INT NOT NULL,
  display_order INT NOT NULL
);
CALL rbac_add_column('rbac_menu_item', 'icon',          'VARCHAR(64) NULL');    -- rbac-11
CALL rbac_add_column('rbac_menu_item', 'roles',         'VARCHAR(512) NULL');   -- rbac-11
CALL rbac_add_column('rbac_menu_item', 'project',       'VARCHAR(255) NULL');   -- rbac-11
CALL rbac_add_column('rbac_menu_item', 'max_role_rank', 'INT NULL');            -- rbac-19

-- 1.7 rbac_audit_event  (rbac-7, rbac-40/41/42)
CREATE TABLE IF NOT EXISTS rbac_audit_event (
  id             INT AUTO_INCREMENT PRIMARY KEY,
  correlation_id VARCHAR(64) NOT NULL,
  entity         VARCHAR(64) NOT NULL,
  action         VARCHAR(64) NOT NULL,
  actor_id       INT NULL,
  actor_name     VARCHAR(255) NULL,
  occurred_at    DATETIME(6) NOT NULL,
  details        VARCHAR(1000) NULL
);
CALL rbac_add_column('rbac_audit_event', 'target_user_name', 'VARCHAR(255) NULL');  -- rbac-42
CALL rbac_add_column('rbac_audit_event', 'org_id',           'INT NULL');           -- rbac-40
CALL rbac_add_column('rbac_audit_event', 'project_id',       'INT NULL');           -- rbac-41

-- 1.8 rbac_environment  (rbac-9)
CREATE TABLE IF NOT EXISTS rbac_environment (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  project_id INT NOT NULL,
  name       VARCHAR(64) NOT NULL,
  config_ref VARCHAR(500) NULL
);

-- 1.9 rbac_identity_projection_target  (rbac-10)
CREATE TABLE IF NOT EXISTS rbac_identity_projection_target (
  id              INT AUTO_INCREMENT PRIMARY KEY,
  project_id      INT NOT NULL,
  target_type     VARCHAR(32) NOT NULL,
  external_ref    VARCHAR(255) NULL,
  sync_status     VARCHAR(32) NOT NULL,
  last_attempt_at DATETIME(6) NULL
);

-- ============================================================================
-- 2. ALTERS TO EXISTING TABLES
-- ============================================================================

-- usm_project.organisation_id  (rbac-8)
CALL rbac_add_column('usm_project', 'organisation_id', 'INT NULL');

-- mlfederatedmodels approval-workflow columns  (rbac-35/36/37)
CALL rbac_add_column('mlfederatedmodels', 'approval_status',         'VARCHAR(50) DEFAULT ''DRAFT''');
CALL rbac_add_column('mlfederatedmodels', 'project_id',              'INT NULL');
CALL rbac_add_column('mlfederatedmodels', 'approved_organization_id','INT NULL');

-- 2.1 comments columns — applied MANUALLY (not via Liquibase), so no changelog
--     records them. Added to the four model/pipeline tables mapped with
--     columnDefinition = "TEXT" in the icip-service entities.
CALL rbac_add_column('mlpipeline',        'comments', 'TEXT NULL');
CALL rbac_add_column('mlfederatedmodels', 'comments', 'TEXT NULL');
CALL rbac_add_column('mldataset',         'comments', 'TEXT NULL');
CALL rbac_add_column('mldatasource',      'comments', 'TEXT NULL');

-- 2.2 mldatasource.created_by — also applied manually (commit e7d3f822). Mapped in
--     ICIPDatasource / ICIPPartialDatasource as VARCHAR(50), updatable = false.
CALL rbac_add_column('mldatasource', 'created_by', 'VARCHAR(50) NULL');

-- ============================================================================
-- 3. SEED DATA (structural — safe on any server)
-- ============================================================================

-- 3.1 Roles, final display names (rbac-1-seed, renamed by rbac-17 and rbac-21)
INSERT INTO rbac_role (name, `rank`)
SELECT v.name, v.rk FROM (
  SELECT 'AI Client' AS name, 0 AS rk UNION ALL
  SELECT 'Developer', 1 UNION ALL
  SELECT 'Project Admin', 2 UNION ALL
  SELECT 'Organization Admin', 3 UNION ALL
  SELECT 'Admin', 4
) v
WHERE NOT EXISTS (SELECT 1 FROM rbac_role r WHERE r.name = v.name);

-- 3.2 Admin-console menu items (rbac-6-seed, rbac-12/14/15, rbac-18 flattened,
--     rbac-26/27 visibility, rbac-24 re-seed). parent_id is NULL.
INSERT INTO rbac_menu_item (label, route, min_role_rank, display_order, icon, roles, max_role_rank)
SELECT v.label, v.route, v.min_rank, v.disp, v.icon, v.roles, NULL FROM (
  SELECT 'Overview'                AS label, '/admin-console/overview'            AS route, 1  AS min_rank, 0 AS disp, 'tachometer'    AS icon, NULL AS roles UNION ALL
  SELECT 'Organizations & Projects', '/admin-console/tenancy',                              2, 1, 'sitemap',        NULL UNION ALL
  SELECT 'Members & Roles',          '/admin-console/access',                               2, 2, 'users',          NULL UNION ALL
  SELECT 'My Drafts',                '/admin-console/publishing',                          99, 3, 'file-text-o',
         'Developer,Project Admin,Organization Admin,Admin' UNION ALL
  SELECT 'Approvals',                '/admin-console/approvals',                            2, 4, 'check-square-o', NULL UNION ALL
  SELECT 'Audit Log',                '/admin-console/audit',                                3, 5, 'history',        NULL UNION ALL
  SELECT 'Menu Configuration',       '/admin-console/menu-configuration',                   4, 6, 'th-list',        NULL UNION ALL
  SELECT 'Asset Catalog',            '/admin-console/catalog',                              1, 8, 'shopping-bag',   NULL UNION ALL
  SELECT 'Identity Sync',            '/admin-console/identity-sync',                        3, 7, 'refresh',        NULL
) v
WHERE NOT EXISTS (SELECT 1 FROM rbac_menu_item m WHERE m.route = v.route);

-- 3.3 Product sidebar items for AI Client, rank 0 (rbac-22/25)
INSERT INTO rbac_menu_item (label, route, min_role_rank, display_order, icon, roles, max_role_rank)
SELECT v.label, v.route, 0, v.disp, v.icon, NULL, NULL FROM (
  SELECT 'Dashboard'           AS label, '/dashboard'                 AS route, 1  AS disp, 'tachometer'   AS icon UNION ALL
  SELECT 'Pipelines',                    '/agent/pipeline',                     2,       'wpexplorer' UNION ALL
  SELECT 'Datasets',                     '/data/datasets',                      3,       'table' UNION ALL
  SELECT 'Models',                       '/data/models',                        4,       'superpowers' UNION ALL
  SELECT 'Connections',                  '/data/connections',                   5,       'plug' UNION ALL
  SELECT 'Adapters',                     '/integration/implementations',        6,       'exchange' UNION ALL
  SELECT 'Agent Directory',              '/agent/directory',                    7,       'address-book' UNION ALL
  SELECT 'Vibe Studio',                  '/vibe/editor',                        8,       'code' UNION ALL
  SELECT 'Skills',                       '/agent/skills',                      10,       'star'
) v
WHERE NOT EXISTS (SELECT 1 FROM rbac_menu_item m WHERE m.label = v.label AND m.route = v.route);

-- 3.4 MTaaS Dashboard product sidebar item, rank 0  (rbac-43)
--     Placed at display_order 2 (directly above Pipelines). The shift and the insert are
--     both skipped when the route already exists, so re-running never shifts twice.
--     The existence check goes through a variable because MySQL cannot SELECT from the
--     table an UPDATE is targeting (error 1093).
SET @mtaas_exists := (SELECT COUNT(*) FROM rbac_menu_item WHERE route = '/agent/mtaas-dashboard');

UPDATE rbac_menu_item
SET display_order = display_order + 1
WHERE @mtaas_exists = 0 AND min_role_rank = 0 AND display_order >= 2;

INSERT INTO rbac_menu_item (label, route, min_role_rank, display_order, icon)
SELECT 'MTaaS Dashboard', '/agent/mtaas-dashboard', 0, 2, 'area-chart'
FROM DUAL
WHERE @mtaas_exists = 0;

-- NOTE: rbac-6-seed deliberately creates NO rbac_role_assignment. The first
-- platform admin is granted by section 5.1 (or manually). See rbac-31.

-- ============================================================================
-- 4. LEGACY usm_* DATA FIXES (structural/permission — needed by the RBAC flow)
-- ============================================================================

-- 4.1 usm_constant sidebar keys follow the display names  (rbac-17, rbac-21)
UPDATE usm_constant SET item = 'Admin Side'              WHERE item = 'platform_admin Side';
UPDATE usm_constant SET item = 'Organization Admin Side' WHERE item = 'org_admin Side';
UPDATE usm_constant SET item = 'Project Admin Side'      WHERE item = 'project_admin Side';
UPDATE usm_constant SET item = 'Developer Side'          WHERE item = 'developer Side';
UPDATE usm_constant SET item = 'AI Client Side'          WHERE item IN ('viewer Side', 'Viewer Side');

-- 4.2 AI Client gets write grants (PUT/POST/DELETE) on pipeline/dataset/connection
--     resources, copied from Developer  (rbac-34 supersedes rbac-28)
INSERT INTO usm_role_permissions (permission, role)
SELECT DISTINCT p.id, client_role.id
FROM usm_role client_role
     JOIN usm_role dev_role
          ON LOWER(dev_role.name) = 'developer'
         AND (dev_role.project_id IS NULL OR dev_role.project_id = client_role.project_id)
     JOIN usm_role_permissions rp ON rp.role = dev_role.id
     JOIN usm_permissions p       ON p.id = rp.permission
     JOIN usm_permission_api pa   ON pa.permission_id = p.id
WHERE LOWER(client_role.name) IN ('viewer', 'ai client')
  AND UPPER(pa.type) IN ('PUT', 'POST', 'DELETE')
  AND (LOWER(pa.api) LIKE '%pipeline%' OR LOWER(pa.api) LIKE '%dataset%'
       OR LOWER(pa.api) LIKE '%datasource%' OR LOWER(pa.api) LIKE '%connection%'
       OR LOWER(pa.api) LIKE '%streamingservices%')
  AND NOT EXISTS (SELECT 1 FROM usm_role_permissions rp2
                  WHERE rp2.role = client_role.id AND rp2.permission = p.id);

-- 4.3 Register the approval-submit endpoint for the permission check  (rbac-30)
INSERT INTO usm_permission_api (permission_id, api, type)
SELECT pa.permission_id, '/api/aip/datasources/approval/project/submit', 'POST'
FROM usm_permission_api pa
WHERE UPPER(pa.type) = 'POST' AND LOWER(pa.api) LIKE '%datasources%'
  AND NOT EXISTS (SELECT 1 FROM usm_permission_api pa2
                  WHERE pa2.api = '/api/aip/datasources/approval/project/submit'
                    AND UPPER(pa2.type) = 'POST')
LIMIT 1;

-- ============================================================================
-- 5. ENVIRONMENT-SPECIFIC DATA MIGRATIONS — REVIEW BEFORE RUNNING
--    These change real user/project data. Skip any block that does not apply.
-- ============================================================================

-- 5.1 Grant the seed 'admin' account platform-wide Admin  (rbac-31)
--     No-op if no user matches. Without this, nobody has an rbac_role_assignment.
INSERT INTO rbac_role_assignment (user_id, role_id, organization_id, project_id, granted_at)
SELECT u.id, r.id, NULL, NULL, NOW(6)
FROM usm_users u JOIN rbac_role r ON r.name = 'Admin'
WHERE (u.user_login = 'admin' OR u.user_email = 'admin@lfn.com')
  AND NOT EXISTS (SELECT 1 FROM rbac_role_assignment ra
                  WHERE ra.user_id = u.id AND ra.role_id = r.id AND ra.revoked_at IS NULL);

-- 5.2 Promote legacy portfolios to organisations and backfill projects  (rbac-16, rbac-38)
--     Requires usm_portfolio to exist on the source. Skip on fresh installs.
INSERT INTO usm_organisation (id, name, status)
SELECT p.id, p.portfolio_name, 'active' FROM usm_portfolio p
WHERE NOT EXISTS (SELECT 1 FROM usm_organisation o WHERE o.id = p.id);
UPDATE usm_organisation o JOIN usm_portfolio p ON p.id = o.id SET o.name = p.portfolio_name;
UPDATE usm_project SET organisation_id = portfolio_id
WHERE organisation_id IS NULL AND portfolio_id IS NOT NULL;

-- 5.3 Normalise user_login to bare IdP username, strip '@domain'  (rbac-33)
--     Changes login keys — auth depends on this. Confirm before running.
UPDATE usm_users u
SET u.user_login = SUBSTRING_INDEX(u.user_login, '@', 1)
WHERE u.user_login LIKE '%@%'
  AND SUBSTRING_INDEX(u.user_login, '@', 1) NOT IN (
      SELECT login FROM (SELECT user_login AS login FROM usm_users) AS existing_logins);

-- ============================================================================
-- 6. VERIFICATION
-- ============================================================================
SELECT TABLE_NAME, COUNT(*) AS column_count
FROM INFORMATION_SCHEMA.COLUMNS
WHERE TABLE_SCHEMA = DATABASE()
  AND TABLE_NAME IN ('rbac_role','rbac_role_assignment','rbac_asset','rbac_asset_version',
                     'rbac_promotion_event','rbac_menu_item','rbac_audit_event',
                     'rbac_environment','rbac_identity_projection_target')
GROUP BY TABLE_NAME ORDER BY TABLE_NAME;

SELECT id, name, `rank` FROM rbac_role ORDER BY `rank`;
SELECT id, label, route, min_role_rank, display_order, icon, roles FROM rbac_menu_item ORDER BY min_role_rank, display_order;

DROP PROCEDURE IF EXISTS rbac_add_column;

-- MTaaS trainer templates for one project (MySQL 8, database essedum_coredb). Safe to re-run.
--
-- Adds templates that point at images which really contain what they run:
--   1. "MTaaS Smoke CPU"                    essedum-train-smoke:v1   no data, no ML libs: proves the platform end to end
--   2. "Hugging Face Text Fine-Tune (CPU)"  essedum-train-hf:v1      real fine-tune; CPU by default, runs on a GPU target too
--   4. "MTaaS Pipeline Runtime (ML, CPU)"   essedum-train-ml:v1      runtime for saved pipelines: pandas, numpy, scipy,
--                                                                    scikit-learn, xgboost, joblib. Not a trainer.
--
-- Why this exists: the seeded template "Hugging Face Text Fine-Tune" runs `train:main` from essedum-train:V21, which
-- is the bare SDK and has no `train` module, so every run dies with "No module named 'train'" (exit 42).
-- Section 3 repoints that seeded template at the trainer image. It does not depend on a GPU node pool: the image has
-- CPU-only torch, so the seeded GPU defaults would queue forever and 8 CPU / 32Gi does not fit a node.
--
-- Prerequisite: the images exist in the registry (see trainers/README.md). Run with the MySQL client of the platform DB.

USE essedum_coredb;

SET @project_id   = 10;
SET @smoke_image  = 'acrreq0762935.azurecr.io/essedum-train-smoke:v1';
SET @hf_image     = 'acrreq0762935.azurecr.io/essedum-train-hf:v1';
SET @ml_image     = 'acrreq0762935.azurecr.io/essedum-train-ml:v1';
SET @retry       = JSON_OBJECT('maxAttempts', 3, 'backoffSeconds', JSON_ARRAY(60, 300, 900));

-- 1. Smoke template -----------------------------------------------------------------------------------------------
SET @smoke_schema = JSON_OBJECT('type', 'object', 'properties', JSON_OBJECT(
  'epochs',           JSON_OBJECT('type', 'integer', 'title', 'Epochs', 'default', 2, 'minimum', 1, 'maximum', 50),
  'steps_per_epoch',  JSON_OBJECT('type', 'integer', 'title', 'Steps per epoch', 'default', 20, 'minimum', 1, 'maximum', 500),
  'step_seconds',     JSON_OBJECT('type', 'number', 'title', 'Seconds per step', 'default', 2, 'minimum', 0, 'maximum', 60),
  'checkpoint_every', JSON_OBJECT('type', 'integer', 'title', 'Checkpoint every N steps', 'default', 10, 'minimum', 1, 'maximum', 500),
  'mode',             JSON_OBJECT('type', 'string', 'title', 'Failure mode', 'default', 'normal',
                        'enum', JSON_ARRAY('normal', 'crash_once', 'crash_always', 'permanent_error', 'oom')),
  'crash_at_step',    JSON_OBJECT('type', 'integer', 'title', 'Crash at step', 'default', 25, 'minimum', 0, 'maximum', 1000),
  'gpu_burn_seconds', JSON_OBJECT('type', 'integer', 'title', 'GPU busy-loop seconds', 'default', 0, 'minimum', 0, 'maximum', 600)));

INSERT INTO training_template
  (name, version, framework, image, entrypoint, description, tags, active,
   param_schema, workflow_def, default_resources, retry_policy, project_id, created_by)
SELECT 'MTaaS Smoke CPU', 1, 'CUSTOM', @smoke_image, 'python -m essedum_train.run smoke_train:main',
       'Platform smoke test. Fake training steps, no dataset and no ML libraries. Writes logs, metrics and checkpoints.',
       JSON_ARRAY('smoke', 'cpu'), 1,
       @smoke_schema, JSON_OBJECT(), JSON_OBJECT('gpus', 0, 'cpu', '500m', 'memory', '1Gi'),
       JSON_OBJECT('maxAttempts', 3, 'backoffSeconds', JSON_ARRAY(15, 30, 60)), @project_id, 'trainer-setup'
FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM training_template WHERE project_id = @project_id AND name = 'MTaaS Smoke CPU' AND version = 1);

-- 2. Hugging Face text classification (CPU default) ----------------------------------------------------------------
SET @hf_schema = JSON_OBJECT('type', 'object', 'required', JSON_ARRAY('epochs', 'optimizer'), 'properties', JSON_OBJECT(
  'model_name',    JSON_OBJECT('type', 'string', 'title', 'Base model', 'default', 'distilbert-base-uncased',
                     'description', 'distilbert-base-uncased is built into the image. Any other model is downloaded from Hugging Face, which needs outbound access.'),
  'epochs',        JSON_OBJECT('type', 'integer', 'title', 'Epochs', 'default', 3, 'minimum', 1, 'maximum', 100),
  'learning_rate', JSON_OBJECT('type', 'number', 'title', 'Learning rate', 'default', 0.00002, 'minimum', 0, 'maximum', 1),
  'batch_size',    JSON_OBJECT('type', 'integer', 'title', 'Batch size', 'default', 16, 'minimum', 1, 'maximum', 512),
  'optimizer',     JSON_OBJECT('type', 'string', 'title', 'Optimizer', 'enum', JSON_ARRAY('adam', 'sgd'), 'default', 'adam'),
  'data_uri',      JSON_OBJECT('type', 'string', 'title', 'Data location (s3 URI)',
                     'description', 's3://aiptest/<projectId>/datasets/<name>/ : csv, tsv, jsonl or json file(s) with a text and a label column. Must be under your project id.'),
  'demo_data',     JSON_OBJECT('type', 'boolean', 'title', 'Use built-in demo data', 'default', CAST('false' AS JSON),
                     'description', 'Trains on 128 built-in sentiment sentences instead of your data. Only to prove the platform works.'),
  'text_column',   JSON_OBJECT('type', 'string', 'title', 'Text column', 'default', 'text'),
  'label_column',  JSON_OBJECT('type', 'string', 'title', 'Label column', 'default', 'label'),
  'max_samples',   JSON_OBJECT('type', 'integer', 'title', 'Max rows (0 = all)', 'default', 0, 'minimum', 0, 'maximum', 10000000),
  'max_length',    JSON_OBJECT('type', 'integer', 'title', 'Max tokens per text', 'default', 128, 'minimum', 8, 'maximum', 512),
  'min_accuracy',  JSON_OBJECT('type', 'number', 'title', 'Minimum validation accuracy', 'default', 0, 'minimum', 0, 'maximum', 1,
                     'description', 'Below this the evaluation gate fails and the run goes to review. 0 disables the gate.')));

INSERT INTO training_template
  (name, version, framework, image, entrypoint, description, tags, active,
   param_schema, workflow_def, default_resources, retry_policy, project_id, created_by)
SELECT 'Hugging Face Text Fine-Tune (CPU)', 1, 'HF', @hf_image, 'python -m essedum_train.run train:main',
       'Fine-tune a transformer for text classification. Runs on CPU by default. Saves a checkpoint every epoch and the model at the end.',
       JSON_ARRAY('nlp', 'huggingface', 'cpu'), 1,
       @hf_schema, JSON_OBJECT(), JSON_OBJECT('gpus', 0, 'cpu', '1', 'memory', '6Gi'),
       @retry, @project_id, 'trainer-setup'
FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM training_template WHERE project_id = @project_id AND name = 'Hugging Face Text Fine-Tune (CPU)' AND version = 1);

-- 3. Repoint the seeded "Hugging Face Text Fine-Tune" (the bare SDK image) at the trainer image --------------------------
UPDATE training_template
SET image = @hf_image, tags = JSON_ARRAY('nlp', 'huggingface', 'cpu'), param_schema = @hf_schema,
    default_resources = JSON_OBJECT('gpus', 0, 'cpu', '1', 'memory', '6Gi'), retry_policy = @retry
WHERE project_id = @project_id AND name = 'Hugging Face Text Fine-Tune' AND image = 'acrreq0762935.azurecr.io/essedum-train:V21';

-- 4. Runtime for saved pipelines ("Run pipeline" in the MTaaS tab) ------------------------------------------------------
-- A pipeline run still needs a template: it supplies the image, resources and retry policy, and the pipeline replaces
-- the trainer command. This one carries the common ML libraries so the `pip install` block at the top of generated
-- scripts finds everything already installed (the pod cannot install packages itself). Parameters are defined by the
-- pipeline code, so the schema is empty. Resources fit a node (about 3.8 CPU / 14 GiB allocatable) and use no GPU.
-- The entrypoint is only used if someone picks this template without a pipeline: it then stops with a usage message.
INSERT INTO training_template
  (name, version, framework, image, entrypoint, description, tags, active,
   param_schema, workflow_def, default_resources, retry_policy, project_id, created_by)
SELECT 'MTaaS Pipeline Runtime (ML, CPU)', 1, 'CUSTOM', @ml_image, 'python -m essedum_train.pipeline',
       'Runtime for saved training pipelines (Run pipeline). Python 3.12 with pandas, numpy, scipy, scikit-learn, xgboost and joblib. CPU only. Not a trainer: pick it together with a saved pipeline.',
       JSON_ARRAY('pipeline', 'ml', 'cpu', 'sklearn', 'xgboost'), 1,
       JSON_OBJECT('type', 'object', 'properties', JSON_OBJECT()), JSON_OBJECT(),
       JSON_OBJECT('gpus', 0, 'cpu', '2', 'memory', '6Gi'),
       JSON_OBJECT('maxAttempts', 2, 'backoffSeconds', JSON_ARRAY(30, 120)), @project_id, 'trainer-setup'
FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM training_template WHERE project_id = @project_id AND name = 'MTaaS Pipeline Runtime (ML, CPU)' AND version = 1);

-- Check
SELECT id, name, version, image, JSON_EXTRACT(default_resources, '$.gpus') AS gpus, active
FROM training_template WHERE project_id = @project_id ORDER BY id;

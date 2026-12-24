# MTaaS trainer images

A template's `image` + `entrypoint` must contain a trainer module. `essedum-train:V21` is only the SDK, so the seeded
template `train:main` failed with `No module named 'train'` (exit 42, `UserError`).

| Image | Module | Use |
|---|---|---|
| `acrreq0762935.azurecr.io/essedum-train-smoke:v1` | `smoke_train:main` | Platform check. No data, no ML libraries, about 10 s. |
| `acrreq0762935.azurecr.io/essedum-train-hf:v1` | `train:main` | Hugging Face text classification. CPU torch, `distilbert-base-uncased` baked in. |

Both are pushed. Templates for project 10 are in [templates.sql](templates.sql).

## Run it successfully

1. **Create the templates and open the callback path** (once): run `templates.sql` and `callback-whitelist.sql`
   against `essedum_coredb`. Both are safe to re-run. Without the second one the run still trains, but ICIP rejects
   every event the pod sends (403), so the UI shows no metrics or checkpoints and can lag behind the pod.
   ICIP picks the new row up within 10 s, with no restart.
2. **Smoke run first.** New run → template *MTaaS Smoke CPU* → defaults (GPUs 0, CPU 500m, Memory 1Gi) → Submit.
   Expected: `RUNNING` within seconds, then `SUCCEEDED` in under a minute, with loss metrics and 2 checkpoints.
   If this fails, the problem is the platform (callbacks, storage), not the trainer.
3. **HF run with demo data.** Template *Hugging Face Text Fine-Tune (CPU)* → tick **Use built-in demo data**
   → Resources: GPUs 0, GPU type (none), CPU 1, Memory 6Gi → Submit. Expected: `SUCCEEDED` in about 1–2 minutes.
   The log says `BUILT-IN DEMO DATA ... NOT your dataset`.
4. **HF run with your data.** Put a file with a text column and a label column in MinIO under your project id, then
   leave *demo data* unticked and set **Data location** to it, for example `s3://aiptest/10/datasets/testing45/data.csv`.
   The wizard's Dataset field is still required. It is recorded as lineage, but the trainer reads `data_uri`
   (this template-only trainer uses `data_uri`; selected-dataset staging is available for saved pipeline runs below).

### Saved pipelines through MTaaS

The MTaaS tab also supports **Run pipeline**. Select saved Python files, SCRIPT or SDK mode, and a compatible
runtime template. The selected template image must include the updated SDK (`essedum_train.pipeline`) and the
pipeline's dependencies, but code changes do not require rebuilding it. Existing template-only execution is unchanged.

Pipeline source and the selected dataset are snapshotted at submission, then staged into `/workspace/code` and
`/workspace/inputs`. Read the local dataset from `ESSEDUM_DATASET_PATH` and parameters from `ESSEDUM_PARAMS`.
SDK functions accept `session` and use the existing checkpoint/metrics/model APIs. Plain scripts restart from the
beginning on retry; checkpoint resume requires SDK mode. There is no implicit demo data or dependency installation.
Use a runtime template whose retry/evaluation policy fits the pipeline.

Rebuild/deploy the SDK runtime image, fetcher, executor, ICIP and UI, and apply migration 013 before using this path.
The child Dockerfiles default to the older SDK base. Build the new SDK image first, then pass
`--build-arg BASE=<new-sdk-image>` when rebuilding `smoke/` or `hf-text/`; simply rebuilding against `V21` will
not add the pipeline runner. Verify the resulting image before publishing:

```bash
docker run --rm --user 10001 --entrypoint python <new-runtime-image> -c "import essedum_train.pipeline"
```

See the [pipeline testing guide](../../docs/MTaaS-Testing-Guide.md#48-run-a-saved-training-pipeline-through-mtaas)
for the complete UI flow, dataset export/file options and runnable examples.

### Uploading the data

Formats: `.csv`, `.tsv`, `.jsonl`, `.json`. Default columns are `text` and `label` (change with *Text column* /
*Label column*). At least 4 rows and 2 distinct labels. The URI must start with your project id, in bucket
`aiptest` or `essedum-training`. Other projects' prefixes are refused.

```bash
kubectl -n aipns port-forward svc/minio-service 9000:9000 &
export AWS_ACCESS_KEY_ID=$(kubectl -n aipns get secret training-executer-secrets -o jsonpath='{.data.storage-access-key}' | base64 -d)
export AWS_SECRET_ACCESS_KEY=$(kubectl -n aipns get secret training-executer-secrets -o jsonpath='{.data.storage-secret-key}' | base64 -d)
aws --endpoint-url http://localhost:9000 s3 cp data.csv s3://aiptest/10/datasets/testing45/data.csv
```

(The MinIO console is on port 9001 of the same service.)

### Results

Under `s3://aiptest/<projectId>/<runUuid>/`: `model/` (fine-tuned model + tokenizer + labels.json), `ckpt/` (one
per epoch, used for resume), `eval/report.json`, `inputs/manifest.json` (file hashes), `logs/attempt-N.log`.
A retry resumes from the latest checkpoint (tested).

## Parameters of the HF template

`model_name`, `epochs`, `learning_rate`, `batch_size`, `optimizer` (adam = AdamW, sgd), `data_uri`, `demo_data`,
`text_column`, `label_column`, `max_samples` (0 = all), `max_length` (128), `min_accuracy` (0 = gate off; below it
the run goes to review).

## Rebuild

```bash
cd essedum-train/trainers
az acr login -n acrreq0762935
docker build -t acrreq0762935.azurecr.io/essedum-train-smoke:v1 smoke/
# behind Zscaler: pass the host CA bundle as a build secret (not stored in the image)
docker build --secret id=cabundle,src=/etc/ssl/certs/ca-certificates.crt \
  -t acrreq0762935.azurecr.io/essedum-train-hf:v1 hf-text/
docker run --rm --user 10001 --entrypoint python acrreq0762935.azurecr.io/essedum-train-hf:v1 -c "import train"   # check, then push
docker push acrreq0762935.azurecr.io/essedum-train-hf:v1
```

`az acr build` does not work here: the registry firewall refuses the ACR Tasks agent IP. Build locally.
Use a new tag for a changed image (`v2`) and update the template, rather than re-pushing `v1`.

Tests for the data handling (no torch needed):
`cd essedum-train && PYTHONPATH=.:trainers/hf-text python3 -m unittest discover -s trainers/hf-text/tests -v`

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `No module named 'train'` | The template still points at `essedum-train:V21`. Run `templates.sql` (section 3 repoints the seeded "Hugging Face Text Fine-Tune"). |
| Pod log: `event METRIC rejected with 403` | `callback-whitelist.sql` was not run (changeset 010 only runs on a fresh database). |
| Run sits in `ADMITTED`, pod in `ImagePullBackOff` | The template's image does not exist. The seeded "PyTorch Image Classifier" uses `essedum/train-torch:1.0`, a placeholder. Stop the run; deactivate or fix the template. |
| UI still shows an old state | The page does not refresh by itself (guide issue F12). Reload it. |
| `No training data ...` | Neither *demo data* nor *Data location* was set. |
| `columns 'text' and 'label' are required; the data has [...]` | Set *Text column* / *Label column*. |
| `data_uri must be under this project's prefix` | The key must start with your project id, for example `10/`. |
| `cannot load model ...` | Only `distilbert-base-uncased` is built in. Other models need outbound access to huggingface.co. |
| Stays `QUEUED` | The run asks for GPUs but the cluster has none. Set GPUs to 0. A stuck GPU run at the head of the queue also blocks runs behind it on the same target: cancel it. |
| Pod `Pending` | CPU/Memory larger than a node's free space. Nodes have about 3.8 CPU / 14 GiB in total. Use CPU 1, Memory 6Gi. |
| Exit 43 / `NEEDS_REVIEW` | Validation accuracy is below *Minimum validation accuracy*. |

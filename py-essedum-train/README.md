# essedum-train

Python SDK baked into every Essedum training image. It gives training code checkpoints, metrics, typed steps, caching, evaluation and lineage through a few calls. It writes to object storage directly (fsspec and s3fs, works with MinIO and S3) and reports to ICIP through the callback URL.

## Typed workflow

```python
from pydantic import BaseModel
from essedum_train import step, Workflow, checkpoint, log_metric, evaluate, Artifact

class PrepOut(BaseModel):
    train: Artifact
    val: Artifact

class TrainOut(BaseModel):
    model: Artifact

@step(cache=True)
def prepare(dataset: Artifact, max_len: int) -> PrepOut:
    train, val = Artifact.from_dir("train"), Artifact.from_dir("val")
    ...  # write files into train.local / val.local
    return PrepOut(train=train, val=val)

@step(checkpointing=True)
def train(data: PrepOut, learning_rate: float, epochs: int) -> TrainOut:
    state = checkpoint.latest()              # None on the first attempt
    start = state.step if state else 0
    ...
    log_metric("loss", loss, global_step)
    checkpoint.save({"model": model.state_dict(), "optim": opt.state_dict()},
                    step=global_step, metrics={"loss": loss})
    return TrainOut(model=Artifact.from_dir("model"))

workflow = Workflow([prepare, train])
```

Set `ESSEDUM_WORKFLOW=module:workflow` in the run's environment. The executor passes it through from the run request.

## Behaviour

- **Binding and validation.** Every step's parameters are resolved before any step runs. A parameter comes from the template params (validated with Pydantic), an earlier step's output (matched by type), or the run input (for `Artifact` parameters). A gap or type mismatch raises `ValidationFailed` (exit 42) before any GPU work starts.
- **Caching.** A step with `cache=True` is keyed by SHA-256 over its name, source hash, code commit, image digest, canonical inputs and input manifest hashes. On a hit it copies the producer's output and skips the step. `cache=False` is the default.
- **Checkpoints.** `save()` snapshots state synchronously, then uploads in a background thread, with at most one upload in flight. Files are written first and `MANIFEST.json` last, with a SHA-256 for each file. A checkpoint without a manifest is ignored. `load()` verifies checksums and restores RNG state.
- **Resume.** When `ESSEDUM_RESUME_FROM` is set, steps before the first checkpointing step are skipped if they recorded an output in this run.
- **Metrics.** Buffered, flushed every 5 s or 200 points.
- **Events.** Each event has an `idempotencyKey`. Failed deliveries retry with exponential backoff, then spool to `events.jsonl`. `drain()` replays the spool.
- **Evaluation.** `evaluate(model, dataset, metrics=..., predict=...)` writes `eval/report.json` and checks the template's gates. A failed gate raises `GateFailed` (exit 43).
- **Hugging Face.** `EssedumCallback` uploads each Trainer checkpoint on save and forwards numeric logs as metrics. Use `EssedumCallback.resume_dir(path)` to resume.

## Exit codes (`python -m essedum_train.run`)

| Code | Meaning |
|---|---|
| 0 | Success |
| 42 | Permanent user error: bad params, schema mismatch, failed assertion |
| 43 | Evaluation gate failed |
| 1 | Anything else: retryable |

## Environment

The executor sets the `ESSEDUM_*` variables. The SDK reads `ESSEDUM_RUN_ID`, `ESSEDUM_ATTEMPT`, `ESSEDUM_PROJECT_ID`, `ESSEDUM_STORAGE_BUCKET`, `ESSEDUM_STORAGE_ENDPOINT`, `ESSEDUM_RESUME_FROM`, `ESSEDUM_CALLBACK_URL`, `ESSEDUM_CALLBACK_TOKEN`, `ESSEDUM_INPUT_URI`, `ESSEDUM_PARAMS`, `ESSEDUM_EVAL_GATES`, `ESSEDUM_WORKFLOW`, `ESSEDUM_IMAGE_DIGEST` and `ESSEDUM_CODE_COMMIT`. Storage credentials come from the standard `AWS_*` variables.

## Security note

Checkpoints and step outputs are pickled. Load them only from the run's own bucket prefix, which the platform controls.

## Tests

```bash
pip install -e ".[test]"
pytest
```

The tests use an in-memory object store (`memory://`) and a fake event sink, so they need no cluster and no MinIO.

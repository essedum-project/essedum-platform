"""MTaaS trainer: fine-tune a Hugging Face model for text classification. Runs on CPU or GPU.

Entry point:  python -m essedum_train.run train:main

Parameters (ESSEDUM_PARAMS, the template's param_schema):
    model_name      Hugging Face model id (default distilbert-base-uncased, baked into the image)
    epochs          default 3
    learning_rate   default 2e-5
    batch_size      default 16
    optimizer       adam (AdamW) or sgd
  Data (one of these, in this order):
    demo_data       true -> a built-in 128-sentence sentiment set. Only to prove the platform works. Not your data.
    data_uri        s3://<bucket>/<projectId>/<path> : a file or a prefix with csv / tsv / jsonl / json files
    (staged)        files already under $ESSEDUM_WORKDIR/inputs, when the platform stages the dataset there
  Optional: text_column (text), label_column (label), max_samples (0 = all), max_length (128),
            min_accuracy (0.0: below it the evaluation gate fails and the run goes to NEEDS_REVIEW), seed (42)

Outputs go through the essedum-train SDK under the run's output prefix: ckpt/ (every epoch, resumable),
model/ (the fine-tuned model and tokenizer), eval/report.json, logs/attempt-N.log.
"""
import csv
import hashlib
import json
import math
import os
import random
import tempfile
from urllib.parse import urlparse

from essedum_train.errors import PermanentError

BAKED_CACHE = "/opt/hf-cache"  # models baked into the image: no download needed at run time
DATA_EXTS = (".csv", ".tsv", ".jsonl", ".json")


def say(session, message):
    print(message, flush=True)
    session.log(message)


# ---- helpers ------------------------------------------------------------------------------------------------------

def cpu_limit():
    """CPUs this container may use. os.cpu_count() reports the node's cores, which would oversubscribe a 1-CPU pod."""
    try:
        quota, period = open("/sys/fs/cgroup/cpu.max").read().split()[:2]
        if quota != "max":
            return max(1, math.ceil(int(quota) / int(period)))
    except (OSError, ValueError):
        pass
    return max(1, os.cpu_count() or 1)


def as_bool(value):
    return value if isinstance(value, bool) else str(value).strip().lower() in ("1", "true", "yes", "y")


def demo_examples():
    subjects = ["movie", "product", "service", "book", "meal", "phone", "game", "hotel"]
    good = ["great", "excellent", "wonderful", "amazing", "fantastic", "lovely", "brilliant", "superb"]
    bad = ["terrible", "awful", "horrible", "disappointing", "dreadful", "poor", "bad", "useless"]
    rows = []
    for s in subjects:
        for g in good:
            rows.append({"text": f"This {s} is {g}.", "label": "positive"})
        for b in bad:
            rows.append({"text": f"This {s} is {b}.", "label": "negative"})
    return rows


# ---- data ---------------------------------------------------------------------------------------------------------

def parse_data_uri(uri, project, allowed_buckets):
    """(bucket, key). Same isolation rule as the platform's input fetcher: only the run's own project prefix."""
    parsed = urlparse(uri)
    if parsed.scheme != "s3" or not parsed.netloc:
        raise PermanentError(f"data_uri must be an s3:// URI, got {uri!r}")
    if parsed.netloc not in allowed_buckets:
        raise PermanentError(f"data_uri bucket must be one of {sorted(allowed_buckets)}, got {parsed.netloc!r}")
    key = parsed.path.lstrip("/")
    if not key.startswith(f"{project}/") or ".." in key.split("/"):
        raise PermanentError(f"data_uri must be under this project's prefix '{project}/' in the bucket, got key {key!r}")
    return parsed.netloc, key


def download_data(uri, dest, project, allowed_buckets, client=None):
    """Downloads one object, or every object under a prefix, into dest. Returns the local file paths."""
    bucket, key = parse_data_uri(uri, project, allowed_buckets)
    if client is None:
        import boto3
        client = boto3.client("s3", endpoint_url=os.environ.get("AWS_ENDPOINT_URL") or None,
                              region_name=os.environ.get("AWS_DEFAULT_REGION") or "us-east-1")
    keys = []
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=key):
        keys += [o["Key"] for o in page.get("Contents", []) if not o["Key"].endswith("/")]
    if key in keys:          # exact object wins over a prefix match such as data.csv vs data.csv.bak
        keys = [key]
    keys = [k for k in keys if k.lower().endswith(DATA_EXTS)]
    if not keys:
        raise PermanentError(f"no {'/'.join(DATA_EXTS)} files found at {uri}. Upload the dataset there first.")
    os.makedirs(dest, exist_ok=True)
    paths = []
    for k in sorted(keys):
        target = os.path.join(dest, os.path.basename(k))
        client.download_file(bucket, k, target)
        paths.append(target)
    return paths


def find_data_files(root):
    found = []
    for base, _dirs, names in os.walk(root):
        found += [os.path.join(base, n) for n in names if n.lower().endswith(DATA_EXTS)]
    return sorted(found)


def read_rows(path):
    lower = path.lower()
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        if lower.endswith((".csv", ".tsv")):
            return list(csv.DictReader(f, delimiter="\t" if lower.endswith(".tsv") else ","))
        if lower.endswith(".jsonl"):
            return [json.loads(line) for line in f if line.strip()]
        body = json.load(f)
    if isinstance(body, dict):
        body = body.get("data") or body.get("rows") or body.get("records") or []
    if not isinstance(body, list):
        raise PermanentError(f"{os.path.basename(path)}: expected a JSON list of objects")
    return body


def build_examples(rows, text_column, label_column, max_samples=0):
    """Returns (texts, label strings). Rows with an empty text or label are dropped."""
    if rows and not (text_column in rows[0] and label_column in rows[0]):
        raise PermanentError(f"columns {text_column!r} and {label_column!r} are required; the data has "
                             f"{sorted(rows[0].keys())}. Set the text_column / label_column parameters.")
    texts, labels = [], []
    for r in rows:
        t, l = r.get(text_column), r.get(label_column)
        if t is None or l is None or not str(t).strip() or not str(l).strip():
            continue
        texts.append(str(t).strip())
        labels.append(str(l).strip())
    if max_samples and len(texts) > max_samples:
        texts, labels = texts[:max_samples], labels[:max_samples]
    if len(texts) < 4:
        raise PermanentError(f"need at least 4 labelled rows, found {len(texts)}")
    if len(set(labels)) < 2:
        raise PermanentError(f"need at least 2 distinct labels, found {sorted(set(labels))}")
    return texts, labels


def split_indices(n, seed):
    """Deterministic 90/10 split. Below 10 rows there is nothing to hold out, so validation reuses the training rows."""
    idx = list(range(n))
    random.Random(seed).shuffle(idx)
    n_val = max(1, n // 10) if n >= 10 else 0
    return (idx[n_val:], idx[:n_val]) if n_val else (idx, idx)


def file_entries(paths):
    out = []
    for p in paths:
        with open(p, "rb") as f:
            body = f.read()
        out.append({"path": os.path.basename(p), "size": len(body), "sha256": hashlib.sha256(body).hexdigest()})
    return out


def load_examples(session, p):
    """(texts, label strings, [{"path","size","sha256"}], description of the source)."""
    ctx = session.ctx
    text_col, label_col = str(p.get("text_column", "text")), str(p.get("label_column", "label"))
    max_samples = int(p.get("max_samples", 0) or 0)
    if as_bool(p.get("demo_data", False)):
        rows = demo_examples()
        body = json.dumps(rows, sort_keys=True).encode()
        entries = [{"path": "demo_data", "size": len(body), "sha256": hashlib.sha256(body).hexdigest()}]
        texts, labels = build_examples(rows, "text", "label", max_samples)
        return texts, labels, entries, "BUILT-IN DEMO DATA (demo_data=true). This is NOT your dataset."
    inputs = os.path.join(ctx.workdir, "inputs")
    if p.get("data_uri"):
        buckets = {ctx.bucket, urlparse(ctx.output_uri).netloc} - {""}
        paths = download_data(str(p["data_uri"]), os.path.join(inputs, "data_uri"), ctx.project, buckets)
        source = f"data_uri {p['data_uri']}"
    else:
        paths = find_data_files(inputs) if os.path.isdir(inputs) else []
        source = f"staged inputs in {inputs}"
    if not paths:
        raise PermanentError(
            "No training data. The platform did not stage the dataset (ESSEDUM_INPUT_URI is empty) and no data_uri "
            "parameter was given. Upload a csv/jsonl file with text and label columns to "
            f"s3://<bucket>/{ctx.project}/datasets/<name>/ and pass it as data_uri, or set demo_data=true to "
            "test the platform with built-in sample data.")
    rows = []
    for path in paths:
        rows += read_rows(path)
    texts, labels = build_examples(rows, text_col, label_col, max_samples)
    return texts, labels, file_entries(paths), f"{source} ({len(paths)} file(s))"


# ---- model --------------------------------------------------------------------------------------------------------

def load_model(name, id2label, workdir):
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    kwargs = dict(num_labels=len(id2label), id2label=id2label, label2id={v: k for k, v in id2label.items()},
                  ignore_mismatched_sizes=True)
    try:  # first the copy baked into the image: no network needed
        tok = AutoTokenizer.from_pretrained(name, cache_dir=BAKED_CACHE, local_files_only=True)
        return tok, AutoModelForSequenceClassification.from_pretrained(name, cache_dir=BAKED_CACHE, local_files_only=True,
                                                                       **kwargs)
    except Exception:
        pass
    try:  # any other model is downloaded into the (writable) workspace
        cache = os.path.join(workdir, "hf-cache")
        return (AutoTokenizer.from_pretrained(name, cache_dir=cache),
                AutoModelForSequenceClassification.from_pretrained(name, cache_dir=cache, **kwargs))
    except Exception as exc:
        raise PermanentError(f"cannot load model {name!r}: it is not baked into this image and downloading it from "
                             f"Hugging Face failed ({type(exc).__name__}: {exc}). Use distilbert-base-uncased, or give "
                             f"the cluster outbound access to huggingface.co.") from exc


def evaluate(model, tok, texts, labels, batch_size, max_length, device):
    import torch
    model.eval()
    correct, total_loss = 0, 0.0
    with torch.no_grad():
        for i in range(0, len(texts), batch_size):
            enc = tok(texts[i:i + batch_size], truncation=True, padding=True, max_length=max_length, return_tensors="pt")
            enc = {k: v.to(device) for k, v in enc.items()}
            y = torch.tensor(labels[i:i + batch_size], device=device)
            out = model(**enc, labels=y)
            total_loss += out.loss.item() * len(y)
            correct += (out.logits.argmax(-1) == y).sum().item()
    model.train()
    return correct / len(texts), total_loss / len(texts)


def package_model(model, tok, id2label):
    """The fine-tuned model as {file name: bytes} for session.save_model."""
    with tempfile.TemporaryDirectory() as d:
        model.save_pretrained(d)
        tok.save_pretrained(d)
        files = {}
        for name in sorted(os.listdir(d)):
            with open(os.path.join(d, name), "rb") as f:
                files[name] = f.read()
    files["labels.json"] = json.dumps({str(k): v for k, v in id2label.items()}, indent=2).encode()
    return files


# ---- entry point --------------------------------------------------------------------------------------------------

def main(session):
    import torch
    import transformers

    p = session.ctx.params
    model_name = str(p.get("model_name", "distilbert-base-uncased"))
    epochs = int(p.get("epochs", 3))
    lr = float(p.get("learning_rate", 2e-5))
    batch_size = int(p.get("batch_size", 16))
    opt_name = str(p.get("optimizer", "adam")).lower()
    max_length = int(p.get("max_length", 128))
    seed = int(p.get("seed", 42))
    min_accuracy = float(p.get("min_accuracy", 0.0))
    if opt_name not in ("adam", "sgd"):
        raise PermanentError(f"optimizer must be adam or sgd, got {opt_name!r}")
    if epochs < 1 or batch_size < 1:
        raise PermanentError("epochs and batch_size must be at least 1")

    threads = cpu_limit()
    torch.set_num_threads(threads)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    say(session, f"run={session.ctx.run_id} attempt={session.ctx.attempt} device={device} cpu_threads={threads} "
                 f"torch={torch.__version__} transformers={transformers.__version__}")
    say(session, f"model={model_name} epochs={epochs} lr={lr} batch_size={batch_size} optimizer={opt_name} "
                 f"max_length={max_length}")

    texts, label_names, entries, source = load_examples(session, p)
    say(session, f"data source: {source}")
    classes = sorted(set(label_names))
    id2label = dict(enumerate(classes))
    to_id = {c: i for i, c in id2label.items()}
    labels = [to_id[l] for l in label_names]
    train_idx, val_idx = split_indices(len(texts), seed)
    say(session, f"{len(texts)} rows, {len(classes)} classes {classes}, train={len(train_idx)} validation={len(val_idx)}")
    session.record_inputs(os.environ.get("ESSEDUM_DATASET_VERSION", ""), entries)

    torch.manual_seed(seed)
    tok, model = load_model(model_name, id2label, session.ctx.workdir)
    model.to(device)
    model.train()
    params = [x for x in model.parameters() if x.requires_grad]
    optimizer = torch.optim.AdamW(params, lr=lr) if opt_name == "adam" else torch.optim.SGD(params, lr=lr, momentum=0.9)

    steps_per_epoch = math.ceil(len(train_idx) / batch_size)
    start_epoch = 0
    resume = session.restore_training_state(model, optimizer)
    if resume is not None:
        start_epoch = (resume.step + 1) // steps_per_epoch
        say(session, f"RESUMED from checkpoint step {resume.step}; continuing at epoch {start_epoch + 1}/{epochs}")

    val_x, val_y = [texts[i] for i in val_idx], [labels[i] for i in val_idx]
    acc, val_loss = 0.0, 0.0
    for epoch in range(start_epoch, epochs):
        order = list(train_idx)
        random.Random(seed + epoch).shuffle(order)
        running = 0.0
        for b in range(steps_per_epoch):
            chunk = order[b * batch_size:(b + 1) * batch_size]
            enc = tok([texts[i] for i in chunk], truncation=True, padding=True, max_length=max_length,
                      return_tensors="pt")
            enc = {k: v.to(device) for k, v in enc.items()}
            y = torch.tensor([labels[i] for i in chunk], device=device)
            loss = model(**enc, labels=y).loss
            loss.backward()
            optimizer.step()
            optimizer.zero_grad()
            step = epoch * steps_per_epoch + b
            running += loss.item()
            session.log_metric("loss", round(loss.item(), 6), step)
        last_step = (epoch + 1) * steps_per_epoch - 1
        acc, val_loss = evaluate(model, tok, val_x, val_y, batch_size, max_length, device)
        session.log_metric("val_accuracy", round(acc, 6), last_step)
        session.log_metric("val_loss", round(val_loss, 6), last_step)
        say(session, f"epoch {epoch + 1}/{epochs} train_loss={running / steps_per_epoch:.4f} "
                     f"val_loss={val_loss:.4f} val_accuracy={acc:.4f}")
        session.save_training_state(model, optimizer, step=last_step, epoch=epoch, wait=True,
                                    metrics={"train_loss": running / steps_per_epoch, "val_loss": val_loss,
                                             "val_accuracy": acc})
        say(session, f"checkpoint saved at step {last_step}")

    if start_epoch >= epochs:  # resumed after the last epoch: nothing left to train, just re-evaluate and package
        acc, val_loss = evaluate(model, tok, val_x, val_y, batch_size, max_length, device)
    uri = session.save_model(package_model(model, tok, id2label))
    say(session, f"model saved to {uri}")
    session.report_evaluation({"accuracy": acc, "loss": val_loss, "rows": len(texts), "classes": len(classes)},
                              passed=acc >= min_accuracy)
    say(session, f"done: val_accuracy={acc:.4f}")

"""Workflow: typed steps that run in order inside one training pod (design: workflow and cache).

    @step(cache=True)
    def prepare(max_len: int) -> PrepOut: ...

    @step(checkpointing=True)              # cache defaults to False for checkpointing steps
    def train(data: PrepOut, learning_rate: float) -> TrainOut: ...

    Workflow([prepare, train]).run()

- Binding: a parameter takes the template parameter of the same name, else an earlier step's output of the same
  name, else the latest earlier output of the same type. Binding and validation finish before the first step runs.
- Each output is validated against its return annotation, its Artifacts are uploaded, and it is recorded as
  <run>/steps/<step>/output/OUTPUT.json. A MANIFEST.json written after it marks the step complete (output SHA-256 and
  the step fingerprint: source, code commit, image, parameters, inputs).
- cache=True: a finished step also gets cache/<project>/<key>/MANIFEST.json, a pointer to that output. A later run
  with the same key skips the step and copies the output record into its own run.
- Resume: on a retry (attempt > 1 or ESSEDUM_RESUME_FROM set) every step with a valid completion record and an
  unchanged fingerprint is skipped, cached or not. The recorded outputs stand in for it, so only the unfinished step
  (which resumes from its checkpoint) and the steps after it run.
- Every step start, end, failure, cache hit and resume skip is reported to ICIP as a STEP event.
"""
import hashlib
import inspect
import json
import os
import sys
import typing
from datetime import datetime, timezone

from pydantic import TypeAdapter, ValidationError

from essedum_train.artifact import map_artifacts, set_step_dir
from essedum_train.cache import MANIFEST_NAME, OUTPUT_NAME, cache_key, source_hash
from essedum_train.checkpoint import sha256
from essedum_train.errors import PermanentError
from essedum_train.run import EXIT_OK, run as run_pod

_session = None  # the session of the running workflow


def current_session():
    """The running workflow's session, for steps that checkpoint or report metrics."""
    if _session is None:
        raise RuntimeError("no workflow is running")
    return _session


class Step:
    def __init__(self, fn, cache, checkpointing):
        self.fn = fn
        self.name = fn.__name__
        self.cache = cache
        self.checkpointing = checkpointing
        self.hints = typing.get_type_hints(fn)
        self.params = list(inspect.signature(fn).parameters)
        for name in self.params:
            if name not in self.hints:
                raise ValueError(f"step {self.name}: parameter {name!r} needs a type annotation")
        if "return" not in self.hints:
            raise ValueError(f"step {self.name} needs a return annotation")
        self.output = self.hints["return"]

    def __call__(self, *args, **kwargs):
        return self.fn(*args, **kwargs)


def step(fn=None, *, cache=None, checkpointing=False):
    """Marks a function as a workflow step. cache defaults to True, or to False when checkpointing=True."""
    def wrap(f):
        return Step(f, cache=(not checkpointing) if cache is None else cache, checkpointing=checkpointing)
    return wrap if fn is None else wrap(fn)


def run_root(ctx, name):
    """Where a step's output lives in this run: <run>/steps/<step>/output/."""
    return f"{ctx.output_prefix}steps/{name}/output/"


def cache_root(ctx):
    return f"s3://{ctx.bucket}/cache/{ctx.project}/"


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_json(storage, uri):
    """The parsed JSON at uri, or None when it is missing or not valid JSON."""
    if not storage.exists(uri):
        return None
    try:
        return json.loads(storage.get_bytes(uri).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None


def _finish_step(storage, ctx, name, out_dir, raw_out, fingerprint):
    """Writes the step output record, then the completion manifest (last, so a half-written step never counts)."""
    storage.put_bytes(out_dir + OUTPUT_NAME, raw_out)
    manifest = {"step": name, "attempt": ctx.attempt, "fingerprint": fingerprint,
                "outputSha256": sha256(raw_out), "createdAt": _now()}
    storage.put_bytes(out_dir + MANIFEST_NAME, json.dumps(manifest, sort_keys=True).encode("utf-8"))


def _recorded_output(storage, out_dir, fingerprint, output_type):
    """The output of a step this run already finished with the same fingerprint, or _MISSING."""
    manifest = _read_json(storage, out_dir + MANIFEST_NAME)
    if not manifest or manifest.get("fingerprint") != fingerprint or not storage.exists(out_dir + OUTPUT_NAME):
        return _MISSING
    raw = storage.get_bytes(out_dir + OUTPUT_NAME)
    if sha256(raw) != manifest.get("outputSha256"):
        return _MISSING
    try:
        return TypeAdapter(output_type).validate_json(raw)
    except ValidationError:
        return _MISSING


def _cached_output(storage, cache_dir, output_type):
    """(raw OUTPUT.json bytes, value, pointer) for a cache entry whose pointed-at output still exists and matches, else None."""
    pointer = _read_json(storage, cache_dir + MANIFEST_NAME)
    if not pointer or not pointer.get("outputUri"):
        return None
    uri = pointer["outputUri"] + OUTPUT_NAME
    if not storage.exists(uri):  # e.g. removed by retention: treat as a miss
        return None
    raw = storage.get_bytes(uri)
    if sha256(raw) != pointer.get("outputSha256"):
        return None
    try:
        return raw, TypeAdapter(output_type).validate_json(raw), pointer
    except ValidationError:
        return None


_MISSING = object()


class Workflow:
    def __init__(self, steps):
        self.steps = list(steps)
        names = [s.name for s in self.steps]
        if len(set(names)) != len(names):
            raise ValueError(f"step names must be unique: {names}")

    def bind(self, params):
        """Returns [(step, {parameter: (source, key)})], where source is "param" or "step". Raises PermanentError."""
        plan, outputs = [], []
        for s in self.steps:
            bindings = {}
            for name in s.params:
                ann = s.hints[name]
                if name in params:
                    try:
                        TypeAdapter(ann).validate_python(params[name])
                    except ValidationError as exc:
                        raise PermanentError(f"step {s.name}: parameter {name!r} does not match {ann}: {exc}") from exc
                    bindings[name] = ("param", name)
                    continue
                same_type = [n for n, t in outputs if t == ann]
                if name in [n for n, _ in outputs]:
                    bindings[name] = ("step", name)
                elif same_type:
                    bindings[name] = ("step", same_type[-1])
                else:
                    raise PermanentError(f"step {s.name}: no template parameter, earlier output, "
                                         f"or output of type {ann} for {name!r}")
            plan.append((s, bindings))
            outputs.append((s.name, s.output))
        return plan

    def __call__(self, session):
        """Runs the workflow inside a session. This is what essedum_train.run calls for the pod's entrypoint."""
        global _session
        plan = self.bind(session.ctx.params)
        _session = session
        try:
            self._execute(session, plan)
        finally:
            _session = None

    def run(self, exit_process=True, **kwargs):
        """Runs the workflow as the pod's entrypoint. Exits with the run's code unless exit_process is False."""
        code = run_pod(self, **kwargs)
        if code != EXIT_OK and exit_process:
            sys.exit(code)
        return code

    def _execute(self, session, plan):
        ctx, storage = session.ctx, session.storage
        resuming = ctx.attempt > 1 or bool(ctx.resume_from)
        values = {}
        for s, bindings in plan:
            raw = {name: ctx.params[key] if source == "param" else values[key]
                   for name, (source, key) in bindings.items()}
            typed = {name: TypeAdapter(s.hints[name]).validate_python(value) for name, value in raw.items()}

            # The fingerprint is the cache key. Every step has one: it ties a completion record to its code and inputs.
            try:
                key = cache_key(s.name, source_hash(s.fn), ctx.code_commit, ctx.image_digest,
                                {name: ctx.params[k] for name, (src, k) in bindings.items() if src == "param"},
                                {name: raw[name] for name, (src, _) in bindings.items() if src == "step"})
            except (TypeError, ValueError) as exc:
                raise PermanentError(f"step {s.name}: parameters are not plain JSON: {exc}") from exc
            out_dir = run_root(ctx, s.name)
            cache_dir = cache_root(ctx) + key + "/"

            if resuming:
                done = _recorded_output(storage, out_dir, key, s.output)
                if done is not _MISSING:
                    values[s.name] = done
                    _report(session, s, "RESUMED", out_dir, key)
                    continue
            if s.cache:
                hit = _cached_output(storage, cache_dir, s.output)
                if hit is not None:
                    raw_out, values[s.name], pointer = hit
                    _finish_step(storage, ctx, s.name, out_dir, raw_out, key)
                    _report(session, s, "CACHE_HIT", cache_dir, key)
                    producer = pointer.get("runId")
                    if producer and producer != ctx.run_id:  # this run used the producer run's step output
                        session.events.lineage("RUN", ctx.run_id, "RUN", producer, "DERIVED_FROM")
                    continue

            # Inputs are fetched only for steps that actually run, so a skipped step downloads nothing.
            kwargs = {name: _localize(value, storage, os.path.join(ctx.workdir, "inputs", s.name, name))
                      for name, value in typed.items()}
            _report(session, s, "STARTED", out_dir, key)
            step_dir = os.path.join(ctx.workdir, "steps", s.name)
            os.makedirs(step_dir, exist_ok=True)
            set_step_dir(step_dir)
            try:
                result = s.fn(**kwargs)
                try:
                    value = TypeAdapter(s.output).validate_python(result)
                except ValidationError as exc:
                    raise PermanentError(f"step {s.name} returned a value that does not match {s.output}: {exc}") from exc
                value = map_artifacts(value, lambda a, sub: _upload(a, storage, _out_prefix(out_dir, sub)))
                raw_out = TypeAdapter(s.output).dump_json(value)
                _finish_step(storage, ctx, s.name, out_dir, raw_out, key)
                if s.cache:
                    pointer = {"key": key, "step": s.name, "runId": ctx.run_id, "outputUri": out_dir,
                               "outputSha256": sha256(raw_out), "createdAt": _now()}
                    storage.put_bytes(cache_dir + MANIFEST_NAME, json.dumps(pointer, sort_keys=True).encode("utf-8"))
            except Exception as exc:
                _report(session, s, "FAILED", out_dir, key, error=str(exc)[:500])
                raise
            finally:
                set_step_dir(None)
            values[s.name] = value
            _report(session, s, "SUCCEEDED", out_dir, key)


def _out_prefix(root, sub):
    return root + "out/" + (sub + "/" if sub else "")


def _upload(artifact, storage, prefix):
    if not artifact.path or not os.path.isdir(artifact.path):
        raise PermanentError(f"artifact has no local directory to upload: {artifact.path!r}")
    for f in artifact.files:
        with open(os.path.join(artifact.path, *f.path.split("/")), "rb") as fh:
            storage.put_bytes(prefix + f.path, fh.read())
    return artifact.model_copy(update={"uri": prefix})


def _localize(value, storage, base):
    return map_artifacts(value, lambda a, sub: _download(a, storage, os.path.join(base, *[p for p in sub.split("/") if p])))


def _download(artifact, storage, dest):
    """Keeps an artifact that is already on local disk. Otherwise fetches its files and checks them against the manifest."""
    if artifact.path and os.path.isdir(artifact.path):
        return artifact
    if not artifact.uri:
        raise PermanentError("artifact has neither a local directory nor a storage URI")
    os.makedirs(dest, exist_ok=True)
    for f in artifact.files:
        data = storage.get_bytes(artifact.uri + f.path)
        if len(data) != f.size or hashlib.sha256(data).hexdigest() != f.sha256:
            raise RuntimeError(f"artifact file {f.path} does not match its manifest")
        target = os.path.join(dest, *f.path.split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "wb") as fh:
            fh.write(data)
    return artifact.model_copy(update={"path": dest})


# SDK status -> ICIP step event. ICIP's StepState has no CACHE_HIT or RESUMED: both are a step that did not run (SKIPPED).
_STEP_EVENTS = {
    "STARTED": ("STEP_STARTED", None, False),
    "SUCCEEDED": ("STEP_FINISHED", "SUCCEEDED", False),
    "FAILED": ("STEP_FINISHED", "FAILED", False),
    "CACHE_HIT": ("STEP_FINISHED", "SKIPPED", True),
    "RESUMED": ("STEP_FINISHED", "SKIPPED", False),
}


def _report(session, s, status, root, key, error=None):
    """Reports a step to ICIP as STEP_STARTED / STEP_FINISHED (payload: stepName, attempt, status, cacheKey, cacheHit, outputUri)."""
    ctx = session.ctx
    event_type, state, cache_hit = _STEP_EVENTS[status]
    payload = {"stepName": s.name, "attempt": ctx.attempt, "cacheKey": key, "cacheHit": cache_hit, "outputUri": root,
               "detail": status}
    if state:
        payload["status"] = state
    if error:
        payload["error"] = error
    session.events.post(event_type, payload, key=f"{ctx.run_id}:{ctx.attempt}:step:{s.name}:{status.lower()}")

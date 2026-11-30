"""Typed workflow: @step, binding, caching, and checkpoint-aware resume.

Bindings are checked for every step before any step runs, so a mismatch fails the
run before GPU work starts. Each step's output is written under the run prefix as
output.json (plus any artifact directories), which is what resume and cache use.
"""
import inspect
import json
import logging
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, get_type_hints

from pydantic import BaseModel, TypeAdapter
from pydantic import ValidationError as PydanticValidationError

from . import cache as cache_mod
from . import lineage
from . import runtime as rt_mod
from .artifact import Artifact, publish
from .errors import PermanentError, ValidationFailed

log = logging.getLogger("essedum_train.workflow")
OUTPUT_JSON = "output.json"


@dataclass
class StepSpec:
    fn: Callable
    name: str
    cache: bool
    checkpointing: bool
    returns: Any = None


def step(fn=None, *, cache: bool = False, checkpointing: bool = False):
    """Mark a function as a workflow step. cache=False is the default."""
    def decorate(f):
        hints = get_type_hints(f)
        f.__essedum_step__ = StepSpec(f, f.__name__, bool(cache), bool(checkpointing),
                                      hints.get("return"))
        return f
    return decorate(fn) if fn is not None else decorate


@dataclass
class Binding:
    kind: str                 # "output" | "input" | "value"
    ref: str = ""             # upstream step name, for "output"
    value: Any = None         # validated value, for "value"


class Workflow:
    def __init__(self, steps: List[Callable]):
        self.specs: List[StepSpec] = []
        for s in steps:
            spec = getattr(s, "__essedum_step__", None)
            if spec is None:
                raise ValueError(f"{s!r} is not decorated with @step")
            self.specs.append(spec)
        names = [s.name for s in self.specs]
        if len(set(names)) != len(names):
            raise ValueError("step names must be unique")

    def plan(self, params: Dict[str, Any], input_artifact: Optional[Artifact]
             ) -> Dict[str, Dict[str, Binding]]:
        """Resolve every parameter of every step. Raises ValidationFailed on any gap."""
        produced: Dict[type, str] = {}
        plan: Dict[str, Dict[str, Binding]] = {}
        for spec in self.specs:
            hints = get_type_hints(spec.fn)
            bindings: Dict[str, Binding] = {}
            for pname, p in inspect.signature(spec.fn).parameters.items():
                ann = hints.get(pname, Any)
                if _is_model(ann) and ann in produced:
                    bindings[pname] = Binding("output", ref=produced[ann])
                elif ann is Artifact and pname not in params:
                    if input_artifact is None:
                        raise ValidationFailed(
                            f"step '{spec.name}': '{pname}' needs the run input, "
                            "but no ESSEDUM_INPUT_URI was given")
                    bindings[pname] = Binding("input")
                elif pname in params:
                    bindings[pname] = Binding(
                        "value", value=_coerce(spec, pname, ann, params[pname]))
                elif p.default is not inspect.Parameter.empty:
                    bindings[pname] = Binding("value", value=p.default)
                else:
                    raise ValidationFailed(
                        f"step '{spec.name}': no value for '{pname}' (not a template "
                        f"parameter, and no earlier step produces {_type_name(ann)})")
            plan[spec.name] = bindings
            if _is_model(spec.returns):
                produced[spec.returns] = spec.name
        return plan

    def run(self, runtime: Optional[rt_mod.Runtime] = None) -> Dict[str, Any]:
        rt = runtime or rt_mod.current()
        ctx = rt.ctx
        input_artifact = rt.input_artifact()
        plan = self.plan(ctx.params, input_artifact)
        resume_idx = self._first_checkpointing() if ctx.resume_from else None
        outputs: Dict[str, Any] = {}

        for idx, spec in enumerate(self.specs):
            out = rt.run.child(f"steps/{spec.name}/output")
            if resume_idx is not None and idx < resume_idx and out.exists(OUTPUT_JSON):
                outputs[spec.name] = _restore(spec, out)
                rt.events.post("STEP_FINISHED", {"step": spec.name, "skipped": "resumed",
                                                 "outputUri": out.uri})
                continue

            kwargs = {arg: _kwarg(b, outputs, input_artifact) for arg, b in plan[spec.name].items()}
            key = None
            if spec.cache:
                inputs = {k: _canonical(v) for k, v in kwargs.items()}
                key = cache_mod.cache_key(spec.name, cache_mod.source_hash(spec.fn),
                                          ctx.code_commit, ctx.image_digest, inputs)
                hit = rt.cache.lookup(key)
                if hit:
                    out.put_bytes(rt.open(hit["outputUri"]).get_bytes(OUTPUT_JSON), OUTPUT_JSON)
                    outputs[spec.name] = _restore(spec, out)
                    rt.events.post("STEP_FINISHED", {"step": spec.name, "cacheHit": True,
                                                     "outputUri": hit["outputUri"]})
                    run_node = lineage.node("RUN", ctx.run_id)
                    out_node = lineage.node("STEP_OUTPUT", hit["outputUri"])
                    lineage.emit(rt.events, [run_node, out_node],
                                 [lineage.edge(run_node, out_node, "DERIVED_FROM")])
                    continue

            rt.events.post("STEP_STARTED", {"step": spec.name, "attempt": ctx.attempt})
            rt.current_step = spec.name
            try:
                result = spec.fn(**kwargs)
            finally:
                rt.current_step = None
            result = _check_return(spec, result)
            out_uri = _persist(result, out)
            if key:
                rt.cache.put(key, out_uri, ctx.run_id)
            rt.events.post("STEP_FINISHED", {"step": spec.name, "cacheHit": False,
                                             "outputUri": out_uri})
            outputs[spec.name] = result
        return outputs

    def _first_checkpointing(self) -> Optional[int]:
        for idx, spec in enumerate(self.specs):
            if spec.checkpointing:
                return idx
        return None


# ---- helpers -------------------------------------------------------------

def _is_model(t: Any) -> bool:
    return isinstance(t, type) and issubclass(t, BaseModel)


def _type_name(t: Any) -> str:
    return getattr(t, "__name__", str(t))


def _coerce(spec: StepSpec, pname: str, ann: Any, value: Any) -> Any:
    try:
        return TypeAdapter(ann).validate_python(value)
    except PydanticValidationError as exc:
        raise ValidationFailed(f"step '{spec.name}': parameter '{pname}' is invalid: {exc}") from exc


def _kwarg(b: Binding, outputs: Dict[str, Any], input_artifact: Optional[Artifact]) -> Any:
    if b.kind == "output":
        return outputs[b.ref]
    if b.kind == "input":
        return input_artifact
    return b.value


def _canonical(v: Any) -> Any:
    """JSON-safe view of a value for the cache key. Artifacts contribute their hash only."""
    if isinstance(v, Artifact):
        return {"artifact": v.sha256 or v.uri}
    if isinstance(v, BaseModel):
        return {k: _canonical(getattr(v, k)) for k in type(v).model_fields}
    if isinstance(v, (list, tuple)):
        return [_canonical(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _canonical(x) for k, x in v.items()}
    return v


def _check_return(spec: StepSpec, result: Any) -> Any:
    ret = spec.returns
    if not _is_model(ret):
        return result
    if isinstance(result, ret):
        return result
    if isinstance(result, dict):
        try:
            return ret.model_validate(result)
        except PydanticValidationError as exc:
            raise PermanentError(f"step '{spec.name}' returned an invalid {ret.__name__}: {exc}") from exc
    raise PermanentError(f"step '{spec.name}' must return {ret.__name__}, got {type(result).__name__}")


def _persist(result: Any, out) -> str:
    if isinstance(result, BaseModel):
        data: Dict[str, Any] = {}
        for name in type(result).model_fields:
            v = getattr(result, name)
            if isinstance(v, Artifact):
                publish(v, out.child(f"artifacts/{name}"))
                data[name] = {"uri": v.uri, "sha256": v.sha256}
            else:
                data[name] = v.model_dump(mode="json") if isinstance(v, BaseModel) else v
    else:
        data = result
    try:
        body = json.dumps(data, sort_keys=True).encode()
    except TypeError as exc:
        raise PermanentError(f"step output is not JSON-serialisable: {exc}") from exc
    out.put_bytes(body, OUTPUT_JSON)
    return out.uri


def _restore(spec: StepSpec, out) -> Any:
    data = json.loads(out.get_bytes(OUTPUT_JSON))
    if _is_model(spec.returns):
        return spec.returns.model_validate(data)
    return data

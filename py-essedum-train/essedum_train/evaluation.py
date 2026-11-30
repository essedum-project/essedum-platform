"""evaluate(): compute metrics, write eval/report.json, enforce the template's gates."""
import json
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

from . import lineage
from .errors import GateFailed, PermanentError
from .runtime import current

SUPPORTED = ("accuracy", "precision", "recall", "f1")


def compute_metrics(y_true: Sequence, y_pred: Sequence,
                    names: Sequence[str] = SUPPORTED) -> Dict[str, float]:
    """Accuracy, plus macro-averaged precision, recall and F1 over every label seen."""
    unknown = [n for n in names if n not in SUPPORTED]
    if unknown:
        raise PermanentError(f"unsupported metrics: {unknown}")
    if not y_true or len(y_true) != len(y_pred):
        raise PermanentError("evaluate() needs at least one example and equal-length predictions")
    pairs = list(zip(y_true, y_pred))
    labels = sorted(set(y_true) | set(y_pred), key=repr)
    precisions, recalls, f1s = [], [], []
    for lab in labels:
        tp = sum(1 for t, p in pairs if t == lab and p == lab)
        fp = sum(1 for t, p in pairs if t != lab and p == lab)
        fn = sum(1 for t, p in pairs if t == lab and p != lab)
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        precisions.append(prec)
        recalls.append(rec)
        f1s.append(2 * prec * rec / (prec + rec) if prec + rec else 0.0)
    n = len(labels)
    full = {
        "accuracy": sum(1 for t, p in pairs if t == p) / len(pairs),
        "precision": sum(precisions) / n,
        "recall": sum(recalls) / n,
        "f1": sum(f1s) / n,
    }
    return {k: full[k] for k in names}


def check_gates(metrics: Dict[str, float], gates: Iterable[Dict[str, Any]]) -> List[str]:
    """Gates look like {"metric": "accuracy", "min": 0.8, "max": 1.0}. Returns failure messages."""
    failures = []
    for gate in gates or []:
        name = gate["metric"]
        value = metrics.get(name)
        if value is None:
            failures.append(f"{name} was not computed")
            continue
        if "min" in gate and value < gate["min"]:
            failures.append(f"{name}={value:.4f} is below min {gate['min']}")
        if "max" in gate and value > gate["max"]:
            failures.append(f"{name}={value:.4f} is above max {gate['max']}")
    return failures


def evaluate(model: Any, dataset: Iterable, metrics: Sequence[str] = ("accuracy", "f1"),
             predict: Optional[Callable[[Any], Any]] = None,
             target: Optional[str] = None, target_kind: str = "CHECKPOINT") -> Dict[str, float]:
    """Run `predict` over a dataset of (x, y) pairs and score the result.

    `model` may be a callable, or an object with .predict(). For an Artifact model,
    pass `predict=` to say how to load and call it. `target` is the checkpoint or
    model URI this evaluation is about, used for lineage.
    """
    rt = current()
    fn = predict if predict is not None else getattr(model, "predict", model)
    if not callable(fn):
        raise PermanentError("evaluate() needs a callable model, or predict=...")
    pairs = list(dataset)
    y_true = [y for _, y in pairs]
    y_pred = [fn(x) for x, _ in pairs]
    values = compute_metrics(y_true, y_pred, tuple(metrics))
    failures = check_gates(values, rt.ctx.eval_gates)
    passed = not failures

    report = {"metrics": values, "gates": rt.ctx.eval_gates, "failures": failures,
              "passed": passed, "examples": len(pairs), "target": target}
    rt.run.child("eval").put_bytes(json.dumps(report, sort_keys=True, indent=2).encode(),
                                   "report.json")
    seq = rt.events.next_seq()
    rt.events.post("EVALUATION",
                   {"metrics": values, "gatePassed": passed, "failures": failures,
                    "target": target},
                   key=rt.events.key("eval", seq))
    if target:
        ev_node = lineage.node("EVALUATION", f"{rt.ctx.run_id}:{seq}")
        tgt_node = lineage.node(target_kind, target)
        lineage.emit(rt.events, [ev_node, tgt_node],
                     [lineage.edge(ev_node, tgt_node, "EVALUATED")])
    if not passed:
        raise GateFailed("evaluation gates failed: " + "; ".join(failures))
    return values

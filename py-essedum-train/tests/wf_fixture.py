"""Workflow loaded by the run-entry tests. Behaviour is chosen with the WF_MODE env var."""
import os

from essedum_train import PermanentError, Workflow, evaluate, step


@step
def work() -> dict:
    mode = os.environ.get("WF_MODE", "ok")
    if mode == "perm":
        raise PermanentError("bad parameters")
    if mode == "gate":
        evaluate(lambda x: 0, [(1, 1), (2, 1)], metrics=["accuracy"])
    if mode == "boom":
        raise KeyError("unexpected")
    return {"mode": mode}


workflow = Workflow([work])

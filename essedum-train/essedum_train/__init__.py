"""essedum-train: the training-side SDK for MTaaS runs.

Used inside the training pod. It reports progress to ICIP (metrics, checkpoints, evaluation) and saves
checkpoints with manifests, so a run can resume after the pod is lost.

Standard library only. The S3 backend needs boto3, which is imported lazily.
"""
from essedum_train.context import Context
from essedum_train.errors import EvaluationGateFailed, PermanentError
from essedum_train.session import Session
from essedum_train.run import run

__all__ = ["Context", "Session", "run", "PermanentError", "EvaluationGateFailed"]
__version__ = "0.1.0"

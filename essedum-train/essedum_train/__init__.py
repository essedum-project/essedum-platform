"""essedum-train: the training-side SDK for MTaaS runs.

Used inside the training pod. It reports progress to ICIP (metrics, checkpoints, evaluation, workflow steps) and saves
checkpoints with manifests, so a run can resume after the pod is lost.

Standard library, plus Pydantic for workflow models (requirements.txt). The S3 backend needs boto3, imported lazily.
"""
from essedum_train.artifact import Artifact
from essedum_train.context import Context
from essedum_train.errors import EvaluationGateFailed, PermanentError
from essedum_train.session import Session
from essedum_train.run import run
from essedum_train.workflow import Workflow, current_session, step

__all__ = ["Artifact", "Context", "Session", "Workflow", "current_session", "step", "run",
           "PermanentError", "EvaluationGateFailed"]
__version__ = "0.1.0"

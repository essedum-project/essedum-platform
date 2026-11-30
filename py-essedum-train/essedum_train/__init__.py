"""essedum-train: checkpoints, metrics, typed steps, caching, evaluation and lineage for
training code running on the Essedum platform."""
from . import checkpoint
from .artifact import Artifact
from .errors import (
    CheckpointError,
    EssedumError,
    GateFailed,
    PermanentError,
    ValidationFailed,
)
from .evaluation import evaluate
from .metrics import log_metric
from .workflow import Workflow, step

__version__ = "0.1.0"

__all__ = [
    "Artifact",
    "CheckpointError",
    "EssedumError",
    "GateFailed",
    "PermanentError",
    "ValidationFailed",
    "Workflow",
    "checkpoint",
    "evaluate",
    "log_metric",
    "step",
]

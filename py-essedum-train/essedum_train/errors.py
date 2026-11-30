"""Exit-code contract shared with the K8s executor and ICIP."""

EXIT_OK = 0
EXIT_RETRYABLE = 1
EXIT_PERMANENT = 42
EXIT_GATE_FAILED = 43


class EssedumError(Exception):
    """Base error. Anything not a subclass is treated as retryable by run.main()."""

    exit_code = EXIT_RETRYABLE


class PermanentError(EssedumError):
    """User error that a retry cannot fix: bad params, schema mismatch, failed assertion."""

    exit_code = EXIT_PERMANENT


class ValidationFailed(PermanentError):
    """Raised before any GPU work starts, when step bindings do not resolve."""


class GateFailed(EssedumError):
    """Evaluation gates from the template were not met."""

    exit_code = EXIT_GATE_FAILED


class CheckpointError(EssedumError):
    """Checkpoint is missing, incomplete or fails its checksum."""

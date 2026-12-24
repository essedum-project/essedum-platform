class PermanentError(Exception):
    """User error that retrying cannot fix (bad params, schema mismatch). Exit code 42: ICIP does not retry."""


class EvaluationGateFailed(Exception):
    """The model did not pass its evaluation gate. Exit code 43: ICIP moves the run to NEEDS_REVIEW."""

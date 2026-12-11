package com.lfn.icip.training.exception;

import org.springframework.http.HttpStatus;

import lombok.Getter;

/** Base of the training error hierarchy. Rendered as {status, code, detail, retryable} by TrainingGlobalExceptionHandler. */
@Getter
public class TrainingException extends RuntimeException {

	private static final long serialVersionUID = 1L;

	private final HttpStatus status;
	private final String code;
	private final boolean retryable;

	public TrainingException(HttpStatus status, String code, String detail, boolean retryable) {
		super(detail);
		this.status = status;
		this.code = code;
		this.retryable = retryable;
	}

	/** 422 for schema-invalid params or template JSON. */
	public static class ValidationException extends TrainingException {
		private static final long serialVersionUID = 1L;

		public ValidationException(String detail) {
			super(HttpStatus.UNPROCESSABLE_ENTITY, "VALIDATION_FAILED", detail, false);
		}
	}

	/** 409 only when a request can never fit the project's quota. */
	public static class QuotaExceededException extends TrainingException {
		private static final long serialVersionUID = 1L;

		public QuotaExceededException(String detail) {
			super(HttpStatus.CONFLICT, "QUOTA_EXCEEDED", detail, false);
		}
	}

	/** 409 for illegal transitions or actions that do not apply to the current state. */
	public static class InvalidStateTransitionException extends TrainingException {
		private static final long serialVersionUID = 1L;

		public InvalidStateTransitionException(String detail) {
			super(HttpStatus.CONFLICT, "STATE_CONFLICT", detail, false);
		}
	}

	/** 503 when the executor (or the target) cannot be reached right now. */
	public static class ExecutorUnavailableException extends TrainingException {
		private static final long serialVersionUID = 1L;

		public ExecutorUnavailableException(String detail) {
			super(HttpStatus.SERVICE_UNAVAILABLE, "EXECUTOR_UNAVAILABLE", detail, true);
		}
	}

	/** 404 for unknown ids (scoped to the caller's project where applicable). */
	public static class ResourceNotFoundException extends TrainingException {
		private static final long serialVersionUID = 1L;

		public ResourceNotFoundException(String detail) {
			super(HttpStatus.NOT_FOUND, "NOT_FOUND", detail, false);
		}
	}

	/** 409 when an Idempotency-Key is reused for a different operation or run. */
	public static class IdempotencyConflictException extends TrainingException {
		private static final long serialVersionUID = 1L;

		public IdempotencyConflictException(String detail) {
			super(HttpStatus.CONFLICT, "IDEMPOTENCY_CONFLICT", detail, false);
		}
	}

	/** 401 for missing or wrong per-run callback token. */
	public static class UnauthorizedRunTokenException extends TrainingException {
		private static final long serialVersionUID = 1L;

		public UnauthorizedRunTokenException(String detail) {
			super(HttpStatus.UNAUTHORIZED, "UNAUTHORIZED", detail, false);
		}
	}
}

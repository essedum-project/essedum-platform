package com.lfn.icip.training.exception;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.springframework.http.HttpStatus;

import lombok.Getter;

/** Base of the training error hierarchy. Rendered as RFC 7807 problem+json by TrainingGlobalExceptionHandler. */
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

	/** 400 for invalid input. {@link #fieldErrors} keys match the UI controls (e.g. params.epochs, dataset.version). */
	public static class ValidationException extends TrainingException {
		private static final long serialVersionUID = 1L;

		private final Map<String, List<String>> fieldErrors;

		public ValidationException(String detail) {
			this(detail, Map.of());
		}

		public ValidationException(String detail, Map<String, List<String>> fieldErrors) {
			super(HttpStatus.BAD_REQUEST, "VALIDATION_FAILED", detail, false);
			this.fieldErrors = fieldErrors == null ? Map.of() : fieldErrors;
		}

		/** A validation error for one field. */
		public static ValidationException field(String field, String message) {
			Map<String, List<String>> errors = new LinkedHashMap<>();
			errors.put(field, List.of(message));
			return new ValidationException(message, errors);
		}

		public Map<String, List<String>> getFieldErrors() {
			return fieldErrors;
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

	/**
	 * 404 for a deployment that has no executor log to stream (a container deployment, not a training run). Unlike
	 * {@link ResourceNotFoundException} a client must not keep retrying it.
	 */
	public static class LogsUnavailableException extends TrainingException {
		private static final long serialVersionUID = 1L;

		public LogsUnavailableException(String detail) {
			super(HttpStatus.NOT_FOUND, "LOGS_UNAVAILABLE", detail, false);
		}
	}

	/** 409 when an Idempotency-Key is reused for a different operation or run. */
	public static class IdempotencyConflictException extends TrainingException {
		private static final long serialVersionUID = 1L;

		public IdempotencyConflictException(String detail) {
			super(HttpStatus.CONFLICT, "IDEMPOTENCY_CONFLICT", detail, false);
		}
	}

	/** 403 for a deployment that exists but belongs to another project (deployment monitor only). */
	public static class ForbiddenException extends TrainingException {
		private static final long serialVersionUID = 1L;

		public ForbiddenException(String detail) {
			super(HttpStatus.FORBIDDEN, "FORBIDDEN", detail, false);
		}
	}

	/** 429 when the caller already holds the maximum number of live log streams (or the instance is at its cap). */
	public static class TooManyRequestsException extends TrainingException {
		private static final long serialVersionUID = 1L;

		public TooManyRequestsException(String detail) {
			super(HttpStatus.TOO_MANY_REQUESTS, "TOO_MANY_REQUESTS", detail, true);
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

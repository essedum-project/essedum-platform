package com.lfn.icip.training.exception;

import java.util.LinkedHashMap;
import java.util.Map;

import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

import com.lfn.icip.training.exception.TrainingException.ValidationException;

/**
 * Renders training errors as RFC 7807 problem+json, the format the MTaaS UI detects (title and status are mandatory).
 * {@code reason} and {@code code} both carry the training error code; {@code retryable} and {@code fieldErrors}
 * are included when they apply.
 */
// Must run before the catch-all GlobalControllerExceptionHandler, which otherwise turns 403/404/409 into 500.
@Order(Ordered.HIGHEST_PRECEDENCE)
@RestControllerAdvice(basePackages = "com.lfn.icip.training")
public class TrainingGlobalExceptionHandler {

	static final MediaType PROBLEM_JSON = MediaType.valueOf("application/problem+json");

	@ExceptionHandler(TrainingException.class)
	public ResponseEntity<Map<String, Object>> handle(TrainingException e) {
		Map<String, Object> body = problem(e.getStatus(), e.getCode(), e.getMessage(), e.isRetryable());
		if (e instanceof ValidationException v && !v.getFieldErrors().isEmpty()) {
			body.put("fieldErrors", v.getFieldErrors());
		}
		return ResponseEntity.status(e.getStatus()).contentType(PROBLEM_JSON).body(body);
	}

	@ExceptionHandler(IllegalArgumentException.class)
	public ResponseEntity<Map<String, Object>> handle(IllegalArgumentException e) {
		Map<String, Object> body = problem(HttpStatus.BAD_REQUEST, "VALIDATION_FAILED", e.getMessage(), false);
		return ResponseEntity.badRequest().contentType(PROBLEM_JSON).body(body);
	}

	static Map<String, Object> problem(HttpStatus status, String code, String detail, boolean retryable) {
		Map<String, Object> body = new LinkedHashMap<>();
		body.put("type", "https://essedum.io/problems/" + code.toLowerCase().replace('_', '-'));
		body.put("title", titleOf(code));
		body.put("status", status.value());
		body.put("detail", detail);
		body.put("reason", code);
		body.put("code", code);
		body.put("retryable", retryable);
		return body;
	}

	static String titleOf(String code) {
		return switch (code) {
			case "VALIDATION_FAILED" -> "Validation failed";
			case "QUOTA_EXCEEDED" -> "Quota exceeded";
			case "STATE_CONFLICT" -> "State conflict";
			case "NOT_FOUND" -> "Not found";
			case "LOGS_UNAVAILABLE" -> "Logs unavailable";
			case "IDEMPOTENCY_CONFLICT" -> "Idempotency conflict";
			case "EXECUTOR_UNAVAILABLE" -> "Executor unavailable";
			case "UNAUTHORIZED" -> "Unauthorized";
			case "FORBIDDEN" -> "Forbidden";
			case "TOO_MANY_REQUESTS" -> "Too many requests";
			default -> "Request failed";
		};
	}
}

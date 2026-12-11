package com.lfn.icip.training.exception;

import java.util.LinkedHashMap;
import java.util.Map;

import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

/** Maps training errors to the monitoring-sample error body: {status, code, detail, retryable}. */
@RestControllerAdvice(basePackages = "com.lfn.icip.training")
public class TrainingGlobalExceptionHandler {

	@ExceptionHandler(TrainingException.class)
	public ResponseEntity<Map<String, Object>> handle(TrainingException e) {
		return ResponseEntity.status(e.getStatus()).body(body(e.getStatus(), e.getCode(), e.getMessage(), e.isRetryable()));
	}

	@ExceptionHandler(IllegalArgumentException.class)
	public ResponseEntity<Map<String, Object>> handle(IllegalArgumentException e) {
		return ResponseEntity.status(HttpStatus.UNPROCESSABLE_ENTITY)
				.body(body(HttpStatus.UNPROCESSABLE_ENTITY, "VALIDATION_FAILED", e.getMessage(), false));
	}

	private static Map<String, Object> body(HttpStatus status, String code, String detail, boolean retryable) {
		Map<String, Object> body = new LinkedHashMap<>();
		body.put("status", status.value());
		body.put("code", code);
		body.put("detail", detail);
		body.put("retryable", retryable);
		return body;
	}
}

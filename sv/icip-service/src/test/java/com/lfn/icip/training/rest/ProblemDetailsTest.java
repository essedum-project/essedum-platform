package com.lfn.icip.training.rest;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.Map;

import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;

import com.lfn.icip.training.exception.TrainingException.QuotaExceededException;
import com.lfn.icip.training.exception.TrainingException.ValidationException;
import com.lfn.icip.training.exception.TrainingGlobalExceptionHandler;

/** Errors render as RFC 7807 problem+json with title, status, reason and fieldErrors. */
class ProblemDetailsTest {

	private final TrainingGlobalExceptionHandler handler = new TrainingGlobalExceptionHandler();

	@Test
	void validationErrorIs400WithFieldErrors() {
		ResponseEntity<Map<String, Object>> res = handler.handle(ValidationException.field("params.epochs", "must be <= 100"));

		assertThat(res.getStatusCode()).isEqualTo(HttpStatus.BAD_REQUEST);
		assertThat(res.getHeaders().getContentType().toString()).isEqualTo("application/problem+json");
		Map<String, Object> body = res.getBody();
		assertThat(body).containsEntry("title", "Validation failed").containsEntry("status", 400)
				.containsEntry("reason", "VALIDATION_FAILED").containsKey("type");
		assertThat(body).extractingByKey("fieldErrors").isEqualTo(Map.of("params.epochs", java.util.List.of("must be <= 100")));
	}

	@Test
	void quotaErrorIs409WithoutFieldErrors() {
		ResponseEntity<Map<String, Object>> res = handler.handle(new QuotaExceededException("Requested 8 GPUs"));

		assertThat(res.getStatusCode()).isEqualTo(HttpStatus.CONFLICT);
		assertThat(res.getBody()).containsEntry("title", "Quota exceeded").containsEntry("reason", "QUOTA_EXCEEDED")
				.containsEntry("type", "https://essedum.io/problems/quota-exceeded").doesNotContainKey("fieldErrors");
	}
}

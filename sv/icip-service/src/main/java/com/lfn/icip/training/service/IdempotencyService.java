package com.lfn.icip.training.service;

import java.util.function.Supplier;

import org.springframework.stereotype.Service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.lfn.icip.training.exception.TrainingException.IdempotencyConflictException;
import com.lfn.icip.training.model.IdempotencyRecord;
import com.lfn.icip.training.repository.IdempotencyRecordRepository;

import lombok.RequiredArgsConstructor;

/**
 * Replays the stored response for a repeated Idempotency-Key on stop / resume / registration retry (MTaaS 4.13).
 * A key reused for a different operation or run is a 409 IDEMPOTENCY_CONFLICT.
 */
@Service
@RequiredArgsConstructor
public class IdempotencyService {

	private final IdempotencyRecordRepository repository;
	private final ObjectMapper mapper;

	public <T> T execute(String key, String operation, Long runId, Class<T> type, Supplier<T> action) {
		if (key == null || key.isBlank()) {
			return action.get();
		}
		var existing = repository.findById(key);
		if (existing.isPresent()) {
			IdempotencyRecord rec = existing.get();
			if (!operation.equals(rec.getOperation()) || !java.util.Objects.equals(runId, rec.getRunId())) {
				throw new IdempotencyConflictException("Idempotency-Key was already used for another operation");
			}
			try {
				return mapper.readValue(rec.getResponseJson(), type);
			} catch (Exception e) {
				throw new IllegalStateException("Stored idempotent response is unreadable", e);
			}
		}
		T result = action.get();
		IdempotencyRecord rec = new IdempotencyRecord();
		rec.setIdempotencyKey(key);
		rec.setOperation(operation);
		rec.setRunId(runId);
		try {
			rec.setResponseJson(mapper.writeValueAsString(result));
		} catch (Exception e) {
			throw new IllegalStateException("Cannot store idempotent response", e);
		}
		repository.save(rec);
		return result;
	}
}

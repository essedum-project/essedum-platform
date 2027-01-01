package com.lfn.icip.training.event;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.lfn.icip.training.dto.TrainingDtos.EventAck;
import com.lfn.icip.training.dto.TrainingDtos.EventEnvelope;
import com.lfn.icip.training.exception.TrainingException.ResourceNotFoundException;
import com.lfn.icip.training.exception.TrainingException.UnauthorizedRunTokenException;
import com.lfn.icip.training.exception.TrainingException.ValidationException;
import com.lfn.icip.training.lineage.LineageService;
import com.lfn.icip.training.model.RunCheckpoint;
import com.lfn.icip.training.model.RunStep;
import com.lfn.icip.training.model.TrainingRun;
import com.lfn.icip.training.model.TrainingRunEvent;
import com.lfn.icip.training.model.enums.StepState;
import com.lfn.icip.training.repository.RunCheckpointRepository;
import com.lfn.icip.training.repository.RunStepRepository;
import com.lfn.icip.training.repository.TrainingRunEventRepository;
import com.lfn.icip.training.repository.TrainingRunRepository;
import com.lfn.icip.training.service.RunLifecycleService;
import com.lfn.icip.training.state.RunStateMachine;
import com.lfn.icip.training.util.TrainingUtil;

import lombok.RequiredArgsConstructor;

/**
 * Ingests SDK / pod events (MTaaS 4.8). Steps: authenticate the per-run token, lock the run row, dedupe on
 * idempotencyKey, route by type, append a monotonic sequence row, then publish after commit.
 */
@Service
@RequiredArgsConstructor
public class RunEventIngestor {

	private static final int METRIC_BATCH = 500;

	private final TrainingRunRepository runRepository;
	private final TrainingRunEventRepository eventRepository;
	private final RunStepRepository stepRepository;
	private final RunCheckpointRepository checkpointRepository;
	private final RunLifecycleService lifecycle;
	private final LineageService lineage;
	private final RunWebSocketPublisher publisher;
	private final TransactionTemplate tx;
	private final JdbcTemplate jdbc;
	private final ObjectMapper mapper;

	private record Outcome(EventAck ack, String publishType) {
	}

	public EventAck ingest(String runUuid, String token, EventEnvelope envelope) {
		if (envelope == null || envelope.type() == null || envelope.idempotencyKey() == null
				|| envelope.idempotencyKey().isBlank()) {
			throw new ValidationException("type and idempotencyKey are required");
		}
		Outcome outcome = tx.execute(status -> doIngest(runUuid, token, envelope));
		if (outcome.publishType() != null) {
			publisher.publishCurrent(runUuid, outcome.publishType());
		}
		return outcome.ack();
	}

	private Outcome doIngest(String runUuid, String token, EventEnvelope env) {
		TrainingRun run = runRepository.lockByRunUuid(runUuid)
				.orElseThrow(() -> new ResourceNotFoundException("Unknown run"));
		if (token == null || token.isBlank() || run.getCallbackTokenHash() == null
				|| !TrainingUtil.constantTimeEquals(TrainingUtil.sha256Hex(token), run.getCallbackTokenHash())) {
			throw new UnauthorizedRunTokenException("Invalid or revoked run token");
		}
		if (eventRepository.existsByIdempotencyKey(env.idempotencyKey())) {
			return new Outcome(new EventAck(true, true, false, null), null);
		}
		String type = env.type().trim().toUpperCase();
		if ("STATE_CHANGED".equals(type) && RunStateMachine.isTerminal(run.getState())) {
			// Never regress a terminal run: acknowledge but do not apply or store.
			return new Outcome(new EventAck(true, false, false, null), null);
		}
		JsonNode payload = env.payload() == null ? mapper.createObjectNode() : env.payload();
		String publishType = null;
		switch (type) {
			case "STATE_CHANGED" -> {
				lifecycle.applyExecutorStatus(run, text(payload, "state"), text(payload, "failureType"), text(payload, "reason"),
						text(payload, "message"));
				publishType = "STATE_CHANGED";
			}
			case "METRIC" -> {
				insertMetrics(run, env, payload);
				publishType = "METRIC";
			}
			case "STEP_STARTED", "STEP_FINISHED" -> {
				upsertStep(run, type, payload);
				publishType = "STEP";
			}
			case "CHECKPOINT_SAVED" -> {
				insertCheckpoint(run, env, payload);
				publishType = "CHECKPOINT";
			}
			case "EVALUATION" -> {
				// stored as an event; the monitoring projection and promotion gate read the latest one
			}
			case "LINEAGE" -> lineage.record(payload);
			default -> throw new ValidationException("Unknown event type " + type);
		}
		long sequence = eventRepository.findTopByRunIdOrderBySequenceDesc(run.getId())
				.map(e -> e.getSequence() + 1).orElse(1L);
		TrainingRunEvent event = new TrainingRunEvent();
		event.setRunId(run.getId());
		event.setSequence(sequence);
		event.setType(type);
		event.setState("STATE_CHANGED".equals(type) ? text(payload, "state") : null);
		event.setPayload(json(payload));
		event.setIdempotencyKey(env.idempotencyKey());
		event.setTs(TrainingUtil.parseTs(env.ts()));
		eventRepository.save(event);
		runRepository.save(run);
		return new Outcome(new EventAck(true, false, true, sequence), publishType);
	}

	/** Accepts {name, step, value, ts} or {points:[...]} or {step, metrics:{name: value}}. */
	private void insertMetrics(TrainingRun run, EventEnvelope env, JsonNode payload) {
		List<Object[]> rows = new ArrayList<>();
		List<JsonNode> points = payload.path("points").isArray()
				? iterate(payload.get("points")) : List.of(payload);
		for (JsonNode point : points) {
			long step = point.path("step").asLong(payload.path("step").asLong(0));
			String ts = point.path("ts").asText(env.ts());
			if (point.path("metrics").isObject()) {
				point.get("metrics").fields().forEachRemaining(e -> {
					if (e.getValue().isNumber()) {
						rows.add(new Object[] { run.getId(), e.getKey(), step, e.getValue().asDouble(),
								TrainingUtil.parseTs(ts) });
					}
				});
			} else if (point.path("value").isNumber()) {
				String name = point.path("name").asText(payload.path("name").asText("metric"));
				rows.add(new Object[] { run.getId(), name, step, point.get("value").asDouble(), TrainingUtil.parseTs(ts) });
			}
		}
		for (int i = 0; i < rows.size(); i += METRIC_BATCH) {
			jdbc.batchUpdate("INSERT INTO run_metric (run_id, name, global_step, value, ts) VALUES (?, ?, ?, ?, ?)",
					rows.subList(i, Math.min(i + METRIC_BATCH, rows.size())));
		}
	}

	private void upsertStep(TrainingRun run, String type, JsonNode payload) {
		String stepName = text(payload, "stepName");
		if (stepName == null) {
			throw new ValidationException("stepName is required for step events");
		}
		int attempt = payload.path("attempt").asInt(run.getCurrentAttempt());
		RunStep step = stepRepository.findByRunIdAndAttemptNoAndStepName(run.getId(), attempt, stepName).orElseGet(() -> {
			RunStep s = new RunStep();
			s.setRunId(run.getId());
			s.setAttemptNo(attempt);
			s.setStepName(stepName);
			return s;
		});
		if ("STEP_STARTED".equals(type)) {
			step.setState(StepState.RUNNING);
			step.setStartedAt(TrainingUtil.now());
		} else {
			String status = text(payload, "status");
			step.setState(status == null ? StepState.SUCCEEDED : StepState.valueOf(status.toUpperCase()));
			step.setEndedAt(TrainingUtil.now());
		}
		step.setCacheKey(text(payload, "cacheKey"));
		step.setCacheHit(payload.path("cacheHit").asBoolean(false));
		step.setOutputUri(text(payload, "outputUri"));
		stepRepository.save(step);
	}

	private void insertCheckpoint(TrainingRun run, EventEnvelope env, JsonNode payload) {
		String uri = text(payload, "uri");
		String manifest = text(payload, "manifestSha256");
		if (uri == null || manifest == null || manifest.isBlank()) {
			throw new ValidationException("uri and manifestSha256 are required for CHECKPOINT_SAVED");
		}
		RunCheckpoint ckpt = new RunCheckpoint();
		ckpt.setRunId(run.getId());
		ckpt.setGlobalStep(payload.path("step").asLong(0));
		ckpt.setEpoch(payload.hasNonNull("epoch") ? payload.get("epoch").asInt() : null);
		ckpt.setUri(uri);
		ckpt.setManifestSha256(manifest);
		ckpt.setSizeBytes(payload.hasNonNull("sizeBytes") ? payload.get("sizeBytes").asLong() : null);
		ckpt.setMetrics(payload.hasNonNull("metrics") ? json(payload.get("metrics")) : null);
		checkpointRepository.save(ckpt);
	}

	private List<JsonNode> iterate(JsonNode array) {
		List<JsonNode> out = new ArrayList<>();
		array.forEach(out::add);
		return out;
	}

	private String json(JsonNode node) {
		try {
			return mapper.writeValueAsString(node);
		} catch (Exception e) {
			throw new IllegalStateException("Cannot serialise event payload", e);
		}
	}

	private static String text(JsonNode node, String field) {
		JsonNode v = node.get(field);
		return v == null || v.isNull() ? null : v.asText();
	}
}

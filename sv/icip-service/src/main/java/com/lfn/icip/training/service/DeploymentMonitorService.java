package com.lfn.icip.training.service;

import java.util.List;
import java.util.Objects;
import java.util.Set;

import org.springframework.data.domain.PageRequest;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentCheckpoint;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentCheckpoints;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentEvent;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentEvents;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentMetricPoint;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentMetricSeries;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentOperation;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentRegistration;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentResumeRequest;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentStatus;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentStep;
import com.lfn.icip.training.dto.TrainingDtos.ActionResponse;
import com.lfn.icip.training.dto.TrainingDtos.CheckpointView;
import com.lfn.icip.training.dto.TrainingDtos.MetricPoint;
import com.lfn.icip.training.dto.TrainingDtos.MetricSeries;
import com.lfn.icip.training.dto.TrainingDtos.RegistrationView;
import com.lfn.icip.training.dto.TrainingDtos.ResumeRequest;
import com.lfn.icip.training.dto.TrainingDtos.RunDetail;
import com.lfn.icip.training.exception.TrainingException.ValidationException;
import com.lfn.icip.training.model.TrainingRun;
import com.lfn.icip.training.model.TrainingRunEvent;
import com.lfn.icip.training.repository.TrainingRunEventRepository;

import lombok.RequiredArgsConstructor;

/**
 * The deployment monitor's view of a run (MTaaS 4.13), in the front-end's field names. The run's own data is read
 * from the run tables; the internal state machine is unchanged.
 */
@Service
@RequiredArgsConstructor
public class DeploymentMonitorService {

	/** Event types the monitor shows. STEP, CHECKPOINT, EVALUATION and LINEAGE stay in the run's event log. */
	private static final Set<String> SHOWN_EVENT_TYPES = Set.of("STATE_CHANGED", "METRIC");
	private static final int DEFAULT_EVENT_LIMIT = 50;
	private static final int MAX_EVENT_LIMIT = 1000;

	private final TrainingRunService runs;
	private final MonitoringQueryService monitoring;
	private final TrainingRunEventRepository eventRepository;
	private final ObjectMapper mapper;

	// ---- reads -----------------------------------------------------------

	@Transactional(readOnly = true)
	public DeploymentStatus status(String deploymentId) {
		RunDetail d = monitoring.detail(deploymentId);
		List<DeploymentStep> steps = d.steps() == null ? List.of()
				: d.steps().stream()
						.map(s -> new DeploymentStep(s.stepName(), DeploymentViews.stepState(s.state()))).toList();
		return new DeploymentStatus(d.runId(), DeploymentViews.state(d.state()),
				DeploymentViews.message(d.state(), d.failureReason()), DeploymentViews.iso(d.startedAt()),
				DeploymentViews.iso(d.finishedAt()), d.failureReason(), steps, registration(d.registration()),
				d.allowedActions() == null ? List.of() : d.allowedActions(), d.version());
	}

	@Transactional(readOnly = true)
	public DeploymentEvents events(String deploymentId, long afterSequence, int limit) {
		TrainingRun run = runs.findByUuid(deploymentId);
		int size = limit <= 0 ? DEFAULT_EVENT_LIMIT : Math.min(limit, MAX_EVENT_LIMIT);
		List<DeploymentEvent> out = eventRepository
				.findByRunIdAndSequenceGreaterThanOrderBySequenceAsc(run.getId(), afterSequence, PageRequest.of(0, size))
				.stream()
				.filter(e -> SHOWN_EVENT_TYPES.contains(e.getType()))
				.map(this::toEvent)
				.filter(Objects::nonNull)
				.toList();
		long latest = eventRepository.findTopByRunIdOrderBySequenceDesc(run.getId())
				.map(TrainingRunEvent::getSequence).orElse(0L);
		return new DeploymentEvents(out, latest);
	}

	@Transactional(readOnly = true)
	public DeploymentMetricSeries metrics(String deploymentId, String name) {
		MetricSeries series = monitoring.metric(deploymentId, name);
		List<DeploymentMetricPoint> points = series.points() == null ? List.of()
				: series.points().stream().map(DeploymentMonitorService::point).toList();
		return new DeploymentMetricSeries(series.name(), series.unit() == null ? "none" : series.unit(), points);
	}

	@Transactional(readOnly = true)
	public DeploymentCheckpoints checkpoints(String deploymentId) {
		List<DeploymentCheckpoint> out = monitoring.checkpoints(deploymentId).checkpoints().stream()
				.map(DeploymentMonitorService::checkpoint).toList();
		return new DeploymentCheckpoints(out);
	}

	// ---- actions ---------------------------------------------------------

	public DeploymentOperation stop(String deploymentId, String idempotencyKey) {
		return operation(monitoring.stop(deploymentId, idempotencyKey));
	}

	/** checkpointId is sent as a string by the front end; it must be the numeric id of a checkpoint of this run. */
	public DeploymentOperation resume(String deploymentId, DeploymentResumeRequest body, String idempotencyKey) {
		Long checkpointId = null;
		String raw = body == null ? null : body.checkpointId();
		if (raw != null && !raw.isBlank()) {
			try {
				checkpointId = Long.valueOf(raw.trim());
			} catch (NumberFormatException e) {
				throw ValidationException.field("checkpointId", "must be the id of a checkpoint of this deployment");
			}
		}
		ResumeRequest request = checkpointId == null ? null : new ResumeRequest(checkpointId);
		return operation(monitoring.resume(deploymentId, request, idempotencyKey));
	}

	public DeploymentOperation retryRegistration(String deploymentId, String idempotencyKey) {
		return operation(monitoring.registrationRetry(deploymentId, idempotencyKey));
	}

	// ---- projections -----------------------------------------------------

	private DeploymentOperation operation(ActionResponse r) {
		return new DeploymentOperation(r.operationId(), r.deploymentId(), DeploymentViews.state(r.state().name()),
				r.attempt(), r.version(), registration(r.registration()));
	}

	private static DeploymentRegistration registration(RegistrationView r) {
		if (r == null) {
			return new DeploymentRegistration("PENDING", null, null);
		}
		return new DeploymentRegistration(DeploymentViews.registrationState(r.state()),
				r.modelId() == null ? null : String.valueOf(r.modelId()), r.failureReason());
	}

	private static DeploymentMetricPoint point(MetricPoint p) {
		return new DeploymentMetricPoint(p.step(), p.value(), DeploymentViews.iso(p.timestamp()));
	}

	private static DeploymentCheckpoint checkpoint(CheckpointView c) {
		return new DeploymentCheckpoint(String.valueOf(c.checkpointId()), c.step(), DeploymentViews.iso(c.createdAt()),
				Boolean.TRUE.equals(c.valid()));
	}

	/**
	 * STATE_CHANGED keeps its state. METRIC becomes one {name, value} event, taken from the last point when the payload
	 * carries a points array. A metric event without a name or a numeric value is skipped.
	 */
	private DeploymentEvent toEvent(TrainingRunEvent e) {
		String timestamp = DeploymentViews.iso(e.getTs());
		if ("STATE_CHANGED".equals(e.getType())) {
			return new DeploymentEvent(e.getSequence(), "STATE_CHANGED", DeploymentViews.state(e.getState()), null, null,
					timestamp);
		}
		JsonNode payload = read(e.getPayload());
		if (payload == null) {
			return null;
		}
		JsonNode point = payload.path("points").isArray() && payload.path("points").size() > 0
				? payload.path("points").get(payload.path("points").size() - 1) : payload;
		String name = point.path("name").asText(payload.path("name").asText(null));
		if (name == null || !point.path("value").isNumber()) {
			return null;
		}
		return new DeploymentEvent(e.getSequence(), "METRIC", null, name, point.get("value").asDouble(), timestamp);
	}

	private JsonNode read(String raw) {
		if (raw == null) {
			return null;
		}
		try {
			return mapper.readTree(raw);
		} catch (JsonProcessingException ex) {
			return null;
		}
	}
}

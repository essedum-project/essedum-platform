package com.lfn.icip.training.service;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

import org.springframework.data.domain.PageRequest;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.lfn.icip.dataset.repository.ICIPDatasourceRepository;
import com.lfn.icip.training.dto.TrainingDtos.ActionResponse;
import com.lfn.icip.training.dto.TrainingDtos.AttemptView;
import com.lfn.icip.training.dto.TrainingDtos.CheckpointsResponse;
import com.lfn.icip.training.dto.TrainingDtos.EventView;
import com.lfn.icip.training.dto.TrainingDtos.EventsResponse;
import com.lfn.icip.training.dto.TrainingDtos.MetricSeries;
import com.lfn.icip.training.dto.TrainingDtos.RegistrationView;
import com.lfn.icip.training.dto.TrainingDtos.ResumeRequest;
import com.lfn.icip.training.dto.TrainingDtos.RunDetail;
import com.lfn.icip.training.dto.TrainingDtos.StepView;
import com.lfn.icip.training.model.ComputeTarget;
import com.lfn.icip.training.model.RunCheckpoint;
import com.lfn.icip.training.model.TrainingTemplate;
import com.lfn.icip.training.model.TrainingRun;
import com.lfn.icip.training.model.enums.RegistrationState;
import com.lfn.icip.training.model.enums.RunState;
import com.lfn.icip.training.repository.ComputeTargetRepository;
import com.lfn.icip.training.repository.RunAttemptRepository;
import com.lfn.icip.training.repository.RunCheckpointRepository;
import com.lfn.icip.training.repository.TrainingTemplateRepository;
import com.lfn.icip.training.repository.RunStepRepository;
import com.lfn.icip.training.repository.TrainingRunEventRepository;

import lombok.RequiredArgsConstructor;

/**
 * Read model and FE-facing facade over the run aggregate (MTaaS 4.13). deploymentId == run UUID.
 * The internal state is authoritative; this class only projects it.
 */
@Service
@RequiredArgsConstructor
public class MonitoringQueryService {

	private final TrainingRunService runs;
	private final PromotionService promotion;
	private final IdempotencyService idempotency;
	private final RunStepRepository stepRepository;
	private final TrainingRunEventRepository eventRepository;
	private final RunCheckpointRepository checkpointRepository;
	private final RunAttemptRepository attemptRepository;
	private final TrainingTemplateRepository templateRepository;
	private final ComputeTargetRepository targetRepository;
	private final ICIPDatasourceRepository datasourceRepository;
	private final ObjectMapper mapper;

	@Transactional(readOnly = true)
	public RunDetail detail(String runUuid) {
		TrainingRun run = runs.findByUuid(runUuid);
		List<StepView> steps = stepRepository.findByRunIdOrderByIdAsc(run.getId()).stream()
				.map(s -> new StepView(s.getStepName(), s.getAttemptNo(), s.getState(), s.getCacheHit(), s.getOutputUri(),
						s.getStartedAt(), s.getEndedAt()))
				.toList();
		JsonNode evaluation = eventRepository.findTopByRunIdAndTypeOrderBySequenceDesc(run.getId(), "EVALUATION")
				.map(e -> read(e.getPayload())).orElse(null);
		RegistrationView registration = new RegistrationView(run.getRegistrationState(), run.getRegisteredModelId(),
				run.getRegistrationFailure());
		String templateName = templateRepository.findById(run.getTemplateId()).map(TrainingTemplate::getName).orElse(null);
		String targetName = targetRepository.findById(run.getComputeTargetId()).map(ComputeTarget::getName).orElse(null);
		List<AttemptView> attempts = attemptRepository.findByRunIdOrderByAttemptNoAsc(run.getId()).stream()
				.map(a -> new AttemptView(a.getAttemptNo(), a.getState().name(), a.getStartedAt(), a.getEndedAt(),
						a.getFailureReason()))
				.toList();
		return new RunDetail(run.getRunUuid(), run.getDisplayName(), run.getProjectId(), run.getTemplateId(), templateName,
				run.getTemplateVersion(), run.getDatasetId(), run.getDatasetVersion(),
				RunViews.object(mapper, run.getResources()), RunViews.uiState(run.getState()), runs.queuePosition(run),
				run.getQueuedAt(), run.getComputeTargetId(), targetName, run.getPriority(),
				RunViews.object(mapper, run.getParams()), attempts, run.getFailureReason(), run.getCurrentAttempt(),
				run.getStartedAt(), run.getEndedAt(), run.getFailureReason(), steps, evaluation, registration,
				allowedActions(run), run.getRowVersion(), run.getConnectionId(), connectionName(run.getConnectionId()), pipeline(run));
	}

	private com.lfn.icip.training.dto.TrainingDtos.PipelineExecution pipeline(TrainingRun run) {
		if (run.getPipelineSnapshot() == null) {
			return null;
		}
		try {
			var snapshot = mapper.readValue(run.getPipelineSnapshot(),
					com.lfn.icip.training.dto.TrainingDtos.PipelineSnapshot.class);
			return new com.lfn.icip.training.dto.TrainingDtos.PipelineExecution(snapshot.name(), snapshot.entrypoint(),
					snapshot.mode(), snapshot.inputUri() + snapshot.datasetFile());
		} catch (com.fasterxml.jackson.core.JsonProcessingException e) {
			throw new IllegalStateException("Invalid persisted pipeline snapshot", e);
		}
	}

	/** Alias (or name) of the run's connection; never its connection details. */
	private String connectionName(Integer connectionId) {
		if (connectionId == null) {
			return null;
		}
		return datasourceRepository.findById(connectionId)
				.map(d -> d.getAlias() != null && !d.getAlias().isBlank() ? d.getAlias() : d.getName())
				.orElse(null);
	}

	@Transactional(readOnly = true)
	public EventsResponse events(String runUuid, long afterSequence, int limit) {
		TrainingRun run = runs.findByUuid(runUuid);
		int size = Math.min(Math.max(limit, 1), 1000);
		List<EventView> events = eventRepository
				.findByRunIdAndSequenceGreaterThanOrderBySequenceAsc(run.getId(), afterSequence, PageRequest.of(0, size))
				.stream()
				.map(e -> new EventView(e.getSequence(), e.getType(), e.getState(), read(e.getPayload()), e.getTs()))
				.toList();
		long latest = eventRepository.findTopByRunIdOrderBySequenceDesc(run.getId())
				.map(e -> e.getSequence()).orElse(0L);
		return new EventsResponse(events, latest);
	}

	@Transactional(readOnly = true)
	public MetricSeries metric(String runUuid, String name) {
		List<MetricSeries> series = runs.metrics(runUuid, name == null ? List.of() : List.of(name), 0L);
		return series.isEmpty() ? new MetricSeries(name, null, List.of()) : series.get(0);
	}

	public CheckpointsResponse checkpoints(String runUuid) {
		return runs.checkpoints(runUuid);
	}

	public ActionResponse stop(String runUuid, String idempotencyKey) {
		return runs.stop(runUuid, idempotencyKey);
	}

	public ActionResponse resume(String runUuid, ResumeRequest req, String idempotencyKey) {
		return runs.resume(runUuid, req, idempotencyKey);
	}

	/** Retries only the registry hand-off; no redeploy. */
	public ActionResponse registrationRetry(String runUuid, String idempotencyKey) {
		TrainingRun run = runs.findByUuid(runUuid);
		return idempotency.execute(idempotencyKey, "REGISTRATION_RETRY", run.getId(), ActionResponse.class, () -> {
			RegistrationView reg = promotion.retryRegistration(runUuid);
			TrainingRun fresh = runs.findByUuid(runUuid);
			return new ActionResponse(UUID.randomUUID().toString(), runUuid, fresh.getState(), fresh.getCurrentAttempt(),
					fresh.getRowVersion(), reg);
		});
	}

	/** Actions derived from state: STOP while admitted/running, RESUME when a valid checkpoint exists, promotion gates. */
	private List<String> allowedActions(TrainingRun run) {
		List<String> actions = new ArrayList<>();
		if (run.getState() == RunState.ADMITTED || run.getState() == RunState.RUNNING
				|| run.getState() == RunState.EVALUATING) {
			actions.add("STOP");
		}
		boolean resumable = run.getState() == RunState.FAILED || run.getState() == RunState.CANCELLED
				|| run.getState() == RunState.NEEDS_REVIEW;
		var pipeline = pipeline(run);
		if (resumable && (pipeline == null || !"SCRIPT".equals(pipeline.mode())) && hasValidCheckpoint(run)) {
			actions.add("RESUME");
		}
		if (run.getState() == RunState.NEEDS_REVIEW) {
			actions.add("APPROVE");
		}
		if (run.getState() == RunState.SUCCEEDED) {
			if (run.getRegistrationState() == RegistrationState.FAILED) {
				actions.add("REGISTRATION_RETRY");
			} else if (run.getRegistrationState() != RegistrationState.REGISTERED
					&& run.getRegistrationState() != RegistrationState.REGISTERING) {
				actions.add("PROMOTE");
			}
		}
		return actions;
	}

	private boolean hasValidCheckpoint(TrainingRun run) {
		return checkpointRepository.findTopByRunIdAndDeletedAtIsNullOrderByGlobalStepDesc(run.getId())
				.map(RunCheckpoint::getManifestSha256).map(m -> m != null && !m.isBlank()).orElse(false);
	}

	private JsonNode read(String raw) {
		try {
			return raw == null ? null : mapper.readTree(raw);
		} catch (Exception e) {
			return null;
		}
	}
}

package com.lfn.icip.training.service;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import org.springframework.context.ApplicationEventPublisher;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Pageable;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.lfn.icip.training.dto.TrainingDtos.ActionResponse;
import com.lfn.icip.training.dto.TrainingDtos.CheckpointView;
import com.lfn.icip.training.dto.TrainingDtos.CheckpointsResponse;
import com.lfn.icip.training.dto.TrainingDtos.LogsResponse;
import com.lfn.icip.training.dto.TrainingDtos.MetricPoint;
import com.lfn.icip.training.dto.TrainingDtos.MetricSeries;
import com.lfn.icip.training.dto.TrainingDtos.QueueEntry;
import com.lfn.icip.training.dto.TrainingDtos.RegistrationView;
import com.lfn.icip.training.dto.TrainingDtos.ResumeRequest;
import com.lfn.icip.training.dto.TrainingDtos.RunSummary;
import com.lfn.icip.training.dto.TrainingDtos.SubmitRunRequest;
import com.lfn.icip.training.dto.TrainingDtos.SubmitRunResponse;
import com.lfn.icip.training.event.RunQueuedEvent;
import com.lfn.icip.training.event.RunWebSocketPublisher;
import com.lfn.icip.training.exception.TrainingException.InvalidStateTransitionException;
import com.lfn.icip.training.exception.TrainingException.QuotaExceededException;
import com.lfn.icip.training.exception.TrainingException.ResourceNotFoundException;
import com.lfn.icip.training.exception.TrainingException.ValidationException;
import com.lfn.icip.training.executor.ExecutorClient;
import com.lfn.icip.training.model.ComputeTarget;
import com.lfn.icip.training.model.GpuQuota;
import com.lfn.icip.training.model.RunAttempt;
import com.lfn.icip.training.model.RunCheckpoint;
import com.lfn.icip.training.model.TrainingRun;
import com.lfn.icip.training.model.TrainingTemplate;
import com.lfn.icip.training.model.enums.RegistrationState;
import com.lfn.icip.training.model.enums.RunState;
import com.lfn.icip.training.repository.ComputeTargetRepository;
import com.lfn.icip.training.repository.RunAttemptRepository;
import com.lfn.icip.training.repository.RunCheckpointRepository;
import com.lfn.icip.training.repository.RunMetricRepository;
import com.lfn.icip.training.repository.TrainingRunRepository;
import com.lfn.icip.training.repository.TrainingTemplateRepository;
import com.lfn.icip.training.state.RunStateMachine;
import com.lfn.icip.training.util.JsonSchemaLite;
import com.lfn.icip.training.util.TrainingUtil;

import lombok.RequiredArgsConstructor;

/** Submit, list, queue, stop, resume, logs, metrics and checkpoints for training runs (MTaaS 4.3, 4.6, 4.9, 4.10). */
@Service
@RequiredArgsConstructor
public class TrainingRunService {

	private static final int DEFAULT_PRIORITY = 50;
	private static final int MAX_METRIC_POINTS_PER_SERIES = 100_000;
	private static final java.util.Set<RunState> STOPPABLE = java.util.Set.of(RunState.QUEUED, RunState.ADMITTED,
			RunState.RUNNING, RunState.EVALUATING, RunState.RETRYING);
	private static final java.util.Set<RunState> RESUMABLE = java.util.Set.of(RunState.FAILED, RunState.CANCELLED,
			RunState.NEEDS_REVIEW);

	private final TrainingRunRepository runRepository;
	private final TrainingTemplateRepository templateRepository;
	private final ComputeTargetRepository targetRepository;
	private final QuotaService quotas;
	private final RunAttemptRepository attemptRepository;
	private final RunCheckpointRepository checkpointRepository;
	private final RunMetricRepository metricRepository;
	private final ExecutorClient executor;
	private final RunLifecycleService lifecycle;
	private final IdempotencyService idempotency;
	private final RunWebSocketPublisher publisher;
	private final ApplicationEventPublisher events;
	private final TransactionTemplate tx;
	private final ObjectMapper mapper;

	/**
	 * Dataset identity from either shape: flat datasetId / datasetVersion (the executor and other callers), or the
	 * nested dataset {id, version} sent by the MTaaS front end. The flat fields win when both are sent.
	 */
	static String datasetIdOf(SubmitRunRequest req) {
		return firstNonBlank(req.datasetId(), req.dataset() == null ? null : req.dataset().id());
	}

	static String datasetVersionOf(SubmitRunRequest req) {
		return firstNonBlank(req.datasetVersion(), req.dataset() == null ? null : req.dataset().version());
	}

	private static String firstNonBlank(String a, String b) {
		if (a != null && !a.isBlank()) {
			return a.trim();
		}
		return b != null && !b.isBlank() ? b.trim() : null;
	}

	/** Design D7: a display name is optional and stored up to 128 characters. Blank means no name. */
	static String cleanDisplayName(String raw) {
		if (raw == null || raw.isBlank()) {
			return null;
		}
		String name = raw.trim();
		if (!name.matches("[A-Za-z0-9_ -]+")) {
			throw new ValidationException("displayName may contain only letters, digits, dash, underscore and space");
		}
		if (name.length() > 128) {
			throw new ValidationException("displayName must be at most 128 characters");
		}
		return name;
	}

	// ---- submit ----------------------------------------------------------

	@Transactional
	public SubmitRunResponse submit(SubmitRunRequest req, String user) {
		if (req.projectId() == null || req.templateId() == null) {
			throw new ValidationException("projectId and templateId are required");
		}
		if (datasetIdOf(req) == null || datasetVersionOf(req) == null) {
			throw new ValidationException("dataset id and version are required (datasetId and datasetVersion, or dataset.id and dataset.version)");
		}
		TrainingTemplate template = templateRepository.findByIdAndProjectId(req.templateId(), req.projectId())
				.orElseThrow(() -> new ResourceNotFoundException("Template not found for project"));
		ComputeTarget target = resolveTarget(req.computeTargetId());
		if (req.templateVersion() != null && !req.templateVersion().equals(template.getVersion())) {
			// The wizard showed a version; never silently run a different one.
			throw new com.lfn.icip.training.exception.TrainingException.InvalidStateTransitionException(
					"Template is now version " + template.getVersion() + "; reopen the wizard and submit again");
		}

		JsonNode schema = read(template.getParamSchema());
		JsonNode params = mapper.valueToTree(req.params() == null ? Map.of() : req.params());
		JsonSchemaLite.validateParams(schema, params);

		Map<String, Object> resources = new LinkedHashMap<>();
		if (template.getDefaultResources() != null) {
			resources.putAll(mapper.convertValue(read(template.getDefaultResources()), new TypeReference<Map<String, Object>>() {
			}));
		}
		if (req.resources() != null) {
			resources.putAll(req.resources());
		}
		int gpus = resources.get("gpus") instanceof Number n ? n.intValue() : 0;
		if (gpus < 0) {
			throw new ValidationException("resources.gpus must be >= 0");
		}

		GpuQuota quota = quotas.find(req.projectId(), target.getId())
				.orElseThrow(() -> new QuotaExceededException("No GPU quota for this project on the compute target"));
		if (gpus > quota.getMaxConcurrentGpus()) {
			throw new QuotaExceededException("Request needs " + gpus + " GPUs but the project quota is "
					+ quota.getMaxConcurrentGpus());
		}

		int priority = req.priority() == null ? DEFAULT_PRIORITY : req.priority();
		if (priority < 0 || priority > 100) {
			throw new ValidationException("priority must be between 0 and 100");
		}
		priority = Math.min(priority, quota.getPriorityCeiling());

		TrainingRun run = new TrainingRun();
		run.setRunUuid(UUID.randomUUID().toString());
		run.setProjectId(req.projectId());
		run.setTemplateId(template.getId());
		run.setTemplateVersion(template.getVersion());
		run.setComputeTargetId(target.getId());
		run.setDatasetId(datasetIdOf(req));
		run.setDatasetVersion(datasetVersionOf(req));
		run.setDisplayName(cleanDisplayName(req.displayName()));
		run.setParams(json(params));
		run.setResources(json(resources));
		run.setPriority((short) priority);
		run.setState(RunState.QUEUED);
		run.setQueuedAt(TrainingUtil.now());
		run.setCurrentAttempt(0);
		run.setRegistrationState(RegistrationState.NOT_APPLICABLE);
		run.setCreatedBy(user == null ? "anonymous" : user);
		run.setRowVersion(0L);
		runRepository.save(run);
		events.publishEvent(new RunQueuedEvent(run.getRunUuid(), run.getProjectId(), target.getId()));
		publisher.publishCurrent(run.getRunUuid(), "STATE_CHANGED");
		return new SubmitRunResponse(run.getRunUuid(), RunState.QUEUED, queuePosition(run), priority);
	}

	// ---- reads -----------------------------------------------------------

	@Transactional(readOnly = true)
	public Page<RunSummary> list(Long projectId, RunState state, int page, int size) {
		Pageable pageable = PageRequest.of(Math.max(page, 0), Math.min(Math.max(size, 1), 200));
		var result = state == null
				? runRepository.findByProjectIdOrderByQueuedAtDesc(projectId, pageable)
				: runRepository.findByProjectIdAndStateOrderByQueuedAtDesc(projectId, state, pageable);
		return result.map(this::summary);
	}

	@Transactional(readOnly = true)
	public TrainingRun findByUuid(String runUuid) {
		return runRepository.findByRunUuid(runUuid)
				.orElseThrow(() -> new ResourceNotFoundException("Run not found"));
	}

	@Transactional(readOnly = true)
	public List<QueueEntry> queue(Long targetId) {
		List<QueueEntry> out = new ArrayList<>();
		for (TrainingRun r : runRepository.findByComputeTargetIdAndStateOrderByPriorityDescQueuedAtAsc(targetId, RunState.QUEUED)) {
			Integer pos = queuePosition(r);
			out.add(new QueueEntry(r.getRunUuid(), r.getProjectId(), r.getPriority(), r.getQueuedAt(), pos));
		}
		return out;
	}

	/**
	 * 1-based index in the admission ordering, counting only runs that could fit their project quota
	 * (MTaaS 4.5). Null when the run is not queued.
	 */
	Integer queuePosition(TrainingRun run) {
		if (run.getState() != RunState.QUEUED) {
			return null;
		}
		int position = 0;
		for (TrainingRun r : runRepository.findByComputeTargetIdAndStateOrderByPriorityDescQueuedAtAsc(run.getComputeTargetId(), RunState.QUEUED)) {
			int need = gpusOf(r.getResources());
			int max = quotas.find(r.getProjectId(), r.getComputeTargetId()).map(GpuQuota::getMaxConcurrentGpus).orElse(0);
			if (need > max) {
				continue;
			}
			position++;
			if (r.getId().equals(run.getId())) {
				return position;
			}
		}
		return null;
	}

	// ---- actions ---------------------------------------------------------

	/** Stop: calls the executor for an active task, then CANCELLED. Idempotent on an already-cancelled run. */
	public ActionResponse stop(String runUuid, String idempotencyKey) {
		TrainingRun run = findByUuid(runUuid);
		return idempotency.execute(idempotencyKey, "STOP", run.getId(), ActionResponse.class, () -> doStop(runUuid));
	}

	private ActionResponse doStop(String runUuid) {
		TrainingRun run = findByUuid(runUuid);
		if (run.getState() == RunState.CANCELLED) {
			return actionResponse(run, null);
		}
		if (!STOPPABLE.contains(run.getState())) {
			throw new InvalidStateTransitionException("Deployment is not running (state " + run.getState() + ")");
		}
		if (run.getState() == RunState.ADMITTED || run.getState() == RunState.RUNNING
				|| run.getState() == RunState.EVALUATING) {
			attemptRepository.findTopByRunIdOrderByAttemptNoDesc(run.getId())
					.filter(a -> a.getExecutorTaskId() != null)
					.ifPresent(a -> executor.stopTask(targetOf(run), a.getExecutorTaskId()));
		}
		ActionResponse response = tx.execute(s -> {
			TrainingRun locked = runRepository.lockByRunUuid(runUuid).orElseThrow();
			if (RunStateMachine.isTerminal(locked.getState()) && locked.getState() != RunState.CANCELLED) {
				throw new InvalidStateTransitionException("Deployment finished while stopping (state " + locked.getState() + ")");
			}
			if (locked.getState() != RunState.CANCELLED) {
				lifecycle.cancel(locked);
			}
			return actionResponse(locked, null);
		});
		publisher.publishCurrent(runUuid, "STATE_CHANGED");
		return response;
	}

	/** Resume: a new attempt from a checkpoint. Chooses the given checkpoint, else the newest valid one, else starts over. */
	public ActionResponse resume(String runUuid, ResumeRequest req, String idempotencyKey) {
		TrainingRun run = findByUuid(runUuid);
		return idempotency.execute(idempotencyKey, "RESUME", run.getId(), ActionResponse.class, () -> doResume(runUuid, req));
	}

	private ActionResponse doResume(String runUuid, ResumeRequest req) {
		TrainingRun run = findByUuid(runUuid);
		if (!RESUMABLE.contains(run.getState())) {
			throw new InvalidStateTransitionException("Deployment is not resumable (state " + run.getState() + ")");
		}
		Long checkpointId = null;
		if (req != null && req.checkpointId() != null) {
			RunCheckpoint c = checkpointRepository.findByIdAndRunId(req.checkpointId(), run.getId())
					.orElseThrow(() -> new ResourceNotFoundException("Checkpoint not found for this run"));
			if (c.getDeletedAt() != null) {
				throw new InvalidStateTransitionException("Checkpoint has been deleted by retention");
			}
			checkpointId = c.getId();
		} else {
			checkpointId = checkpointRepository.findTopByRunIdAndDeletedAtIsNullOrderByGlobalStepDesc(run.getId())
					.map(RunCheckpoint::getId).orElse(null);
		}
		Long chosen = checkpointId;
		return tx.execute(s -> {
			TrainingRun locked = runRepository.lockByRunUuid(runUuid).orElseThrow();
			lifecycle.move(locked, RunState.QUEUED);
			locked.setResumeCheckpointId(chosen);
			locked.setQueuedAt(TrainingUtil.now());
			locked.setEndedAt(null);
			locked.setFailureReason(null);
			runRepository.save(locked);
			return actionResponse(locked, null);
		});
	}

	// ---- logs, metrics, checkpoints -------------------------------------

	public LogsResponse logs(String runUuid, Integer attemptNo) {
		TrainingRun run = findByUuid(runUuid);
		RunAttempt attempt = attemptNo == null
				? attemptRepository.findTopByRunIdOrderByAttemptNoDesc(run.getId()).orElse(null)
				: attemptRepository.findByRunIdAndAttemptNo(run.getId(), attemptNo).orElse(null);
		if (attempt == null || attempt.getExecutorTaskId() == null) {
			throw new ResourceNotFoundException("No executor task for this attempt");
		}
		String text = executor.logs(targetOf(run), attempt.getExecutorTaskId(), 500, false);
		return new LogsResponse(runUuid, attempt.getAttemptNo(), text);
	}

	@Transactional(readOnly = true)
	public List<MetricSeries> metrics(String runUuid, List<String> names, long fromStep) {
		TrainingRun run = findByUuid(runUuid);
		List<String> wanted = names == null || names.isEmpty() ? metricRepository.findDistinctNames(run.getId()) : names;
		List<MetricSeries> out = new ArrayList<>();
		for (String name : wanted) {
			List<MetricPoint> points = metricRepository
					.findByRunIdAndNameAndGlobalStepGreaterThanEqualOrderByGlobalStepAsc(run.getId(), name, fromStep)
					.stream()
					.limit(MAX_METRIC_POINTS_PER_SERIES)
					.map(m -> new MetricPoint(m.getGlobalStep(), m.getValue(), m.getTs()))
					.toList();
			out.add(new MetricSeries(name, null, Downsampler.lttb(points, Downsampler.MAX_POINTS)));
		}
		return out;
	}

	@Transactional(readOnly = true)
	public CheckpointsResponse checkpoints(String runUuid) {
		TrainingRun run = findByUuid(runUuid);
		List<CheckpointView> list = checkpointRepository.findByRunIdOrderByGlobalStepDesc(run.getId()).stream()
				.map(c -> new CheckpointView(c.getId(), c.getGlobalStep(), c.getCreatedAt(), isValid(c), c.getBest(), c.getUri()))
				.toList();
		return new CheckpointsResponse(list);
	}

	/** Marks exactly one checkpoint as best per run. */
	@Transactional
	public CheckpointView markBest(String runUuid, Long checkpointId) {
		TrainingRun run = findByUuid(runUuid);
		RunCheckpoint target = checkpointRepository.findByIdAndRunId(checkpointId, run.getId())
				.orElseThrow(() -> new ResourceNotFoundException("Checkpoint not found for this run"));
		for (RunCheckpoint c : checkpointRepository.findByRunIdOrderByGlobalStepDesc(run.getId())) {
			if (Boolean.TRUE.equals(c.getBest()) && !c.getId().equals(checkpointId)) {
				c.setBest(false);
				checkpointRepository.save(c);
			}
		}
		target.setBest(true);
		checkpointRepository.save(target);
		return new CheckpointView(target.getId(), target.getGlobalStep(), target.getCreatedAt(), isValid(target), true, target.getUri());
	}

	// ---- projections -----------------------------------------------------

	public RunSummary summary(TrainingRun r) {
		return new RunSummary(r.getRunUuid(), r.getProjectId(), r.getState(), r.getPriority(), r.getCurrentAttempt(),
				r.getQueuedAt(), r.getStartedAt(), r.getEndedAt(), r.getFailureReason(), r.getDisplayName());
	}

	ActionResponse actionResponse(TrainingRun run, String operationId) {
		RegistrationView reg = new RegistrationView(run.getRegistrationState(), run.getRegisteredModelId(),
				run.getRegistrationFailure());
		int attempt = run.getState() == RunState.QUEUED ? run.getCurrentAttempt() + 1 : run.getCurrentAttempt();
		return new ActionResponse(operationId == null ? UUID.randomUUID().toString() : operationId, run.getRunUuid(),
				run.getState(), attempt, run.getRowVersion(), reg);
	}

	boolean isValid(RunCheckpoint c) {
		return c.getDeletedAt() == null && c.getManifestSha256() != null && !c.getManifestSha256().isBlank();
	}

	private ComputeTarget resolveTarget(Long id) {
		ComputeTarget target = id != null
				? targetRepository.findById(id).orElseThrow(() -> new ResourceNotFoundException("Compute target not found"))
				: targetRepository.findByEnabledTrueOrderByIdAsc().stream().findFirst()
						.orElseThrow(() -> new ResourceNotFoundException("No enabled compute target"));
		if (!Boolean.TRUE.equals(target.getEnabled())) {
			throw new ValidationException("Compute target is disabled");
		}
		return target;
	}

	private ComputeTarget targetOf(TrainingRun run) {
		return targetRepository.findById(run.getComputeTargetId())
				.orElseThrow(() -> new ResourceNotFoundException("Compute target not found"));
	}

	int gpusOf(String resourcesJson) {
		try {
			return mapper.readTree(resourcesJson).path("gpus").asInt(0);
		} catch (Exception e) {
			return 0;
		}
	}

	private JsonNode read(String raw) {
		try {
			return mapper.readTree(raw);
		} catch (Exception e) {
			throw new IllegalStateException("Stored JSON is unreadable", e);
		}
	}

	private String json(Object value) {
		try {
			return mapper.writeValueAsString(value);
		} catch (Exception e) {
			throw new ValidationException("Value is not serialisable as JSON");
		}
	}
}

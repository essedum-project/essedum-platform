package com.lfn.icip.training.service;

import java.io.Closeable;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.Collection;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.stream.Collectors;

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
import com.lfn.icip.training.model.enums.TargetStatus;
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
	/** Log lines returned when the caller gives no tail; the executor accepts at most MAX_LOG_TAIL. */
	static final int DEFAULT_LOG_TAIL = 500;
	static final int MAX_LOG_TAIL = 100_000;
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
	private final com.lfn.icip.dataset.service.impl.ICIPDatasetService datasetService;
	private final com.lfn.icip.dataset.repository.ICIPDatasourceRepository datasourceRepository;
	private final TrainingPipelineService pipelines;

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

	/** A pipeline name is optional, trimmed and stored up to 128 characters. Blank means not from a pipeline. */
	static String cleanPipelineName(String raw) {
		if (raw == null || raw.isBlank()) {
			return null;
		}
		String name = raw.trim();
		if (name.length() > 128) {
			throw ValidationException.field("pipelineName", "must be at most 128 characters");
		}
		return name;
	}

	private static final int MAX_GPUS = 64;
	private static final java.util.regex.Pattern CPU_QTY = java.util.regex.Pattern.compile("^(\\d+(\\.\\d+)?)m?$");
	private static final java.util.regex.Pattern MEMORY_QTY = java.util.regex.Pattern
			.compile("^(\\d+(\\.\\d+)?)(Ki|Mi|Gi|Ti|K|M|G|T)?$");

	/** Checks the merged resources the executor will receive and returns the GPU count (0..64, whole number). */
	static int validateResources(Map<String, Object> resources) {
		Object rawGpus = resources.get("gpus");
		int gpus = 0;
		if (rawGpus != null) {
			if (!(rawGpus instanceof Number n) || n.doubleValue() != Math.floor(n.doubleValue())
					|| Double.isInfinite(n.doubleValue())) {
				throw ValidationException.field("resources.gpus", "must be a whole number");
			}
			if (n.doubleValue() < 0 || n.doubleValue() > MAX_GPUS) {
				throw ValidationException.field("resources.gpus", "must be between 0 and " + MAX_GPUS);
			}
			gpus = n.intValue();
		}
		checkQuantity(resources, "cpu", CPU_QTY, "a positive CPU quantity such as 4 or 500m");
		checkQuantity(resources, "memory", MEMORY_QTY, "a positive memory quantity such as 16Gi");
		return gpus;
	}

	private static void checkQuantity(Map<String, Object> resources, String key, java.util.regex.Pattern pattern,
			String expected) {
		Object raw = resources.get(key);
		if (raw == null) {
			return;
		}
		var m = pattern.matcher(String.valueOf(raw).trim());
		if (!m.matches() || Double.parseDouble(m.group(1)) <= 0) {
			throw ValidationException.field("resources." + key, "must be " + expected);
		}
	}

	// ---- submit ----------------------------------------------------------

	@Transactional
	public SubmitRunResponse submit(SubmitRunRequest req, String user) {
		if (req.projectId() == null || req.templateId() == null) {
			throw ValidationException.field("templateId", "projectId and templateId are required");
		}
		if (datasetIdOf(req) == null) {
			throw ValidationException.field("dataset.id", "dataset id is required");
		}
		if (datasetVersionOf(req) == null) {
			throw ValidationException.field("dataset.version", "dataset version is required");
		}
		if (req.organization() == null || req.organization().isBlank()) {
			throw ValidationException.field("organization", "organization is required to resolve the dataset");
		}
		com.lfn.icip.dataset.model.ICIPDataset dataset = datasetService.getDatasetVisibleToOrg(datasetIdOf(req), req.organization().trim());
		if (dataset == null) {
			throw ValidationException.field("dataset.id", "dataset not found in organization " + req.organization().trim());
		}
		String currentVersion = UserViewService.fingerprint(dataset);
		if (!currentVersion.equals(datasetVersionOf(req))) {
			// The wizard showed another definition of this dataset; never silently train on different data.
			throw new InvalidStateTransitionException("Dataset " + datasetIdOf(req) + " has changed (now version "
					+ currentVersion + "); reopen the wizard and submit again");
		}
		TrainingTemplate template = templateRepository.findByIdAndProjectId(req.templateId(), req.projectId())
				.orElseThrow(() -> new ResourceNotFoundException("Template not found for project"));
		if (!Boolean.TRUE.equals(template.getActive())) {
			throw ValidationException.field("templateId", "template is inactive");
		}
		ComputeTarget target = req.connectionId() != null
				? targetForConnection(req.connectionId(), req.computeTargetId(), req.organization().trim())
				: resolveTarget(req.computeTargetId());
		if (!Boolean.TRUE.equals(target.getEnabled()) || target.getStatus() == TargetStatus.UNREACHABLE) {
			throw ValidationException.field("computeTargetId", "target unavailable");
		}
		if (req.templateVersion() != null && !req.templateVersion().equals(template.getVersion())) {
			// The wizard showed a version; never silently run a different one.
			throw new com.lfn.icip.training.exception.TrainingException.InvalidStateTransitionException(
					"Template is now version " + template.getVersion() + "; reopen the wizard and submit again");
		}

		JsonNode schema = read(template.getParamSchema());
		JsonNode params = mapper.valueToTree(req.params() == null ? Map.of() : req.params());
		if (req.pipeline() == null) {
			JsonSchemaLite.validateParams(schema, params);
		}

		Map<String, Object> resources = new LinkedHashMap<>();
		if (template.getDefaultResources() != null) {
			resources.putAll(mapper.convertValue(read(template.getDefaultResources()), new TypeReference<Map<String, Object>>() {
			}));
		}
		if (req.resources() != null) {
			resources.putAll(req.resources());
		}
		int gpus = validateResources(resources);

		GpuQuota quota = quotas.find(req.projectId(), target.getId())
				.orElseThrow(() -> new QuotaExceededException("No GPU quota for this project on the compute target"));
		if (gpus > quota.getMaxConcurrentGpus()) {
			throw new QuotaExceededException("Request needs " + gpus + " GPUs but the project quota is "
					+ quota.getMaxConcurrentGpus());
		}

		int priority = req.priority() == null ? DEFAULT_PRIORITY : req.priority();
		if (priority < 0 || priority > 100) {
			throw ValidationException.field("priority", "must be between 0 and 100");
		}
		priority = Math.min(priority, quota.getPriorityCeiling());

		TrainingRun run = new TrainingRun();
		run.setRunUuid(UUID.randomUUID().toString());
		run.setProjectId(req.projectId());
		run.setTemplateId(template.getId());
		run.setTemplateVersion(template.getVersion());
		run.setComputeTargetId(target.getId());
		run.setConnectionId(req.connectionId());
		run.setDatasetId(datasetIdOf(req));
		run.setDatasetVersion(datasetVersionOf(req));
		run.setOrganization(dataset.getOrganization() != null ? dataset.getOrganization() : req.organization().trim());
		run.setDisplayName(cleanDisplayName(req.displayName()));
		run.setPipelineName(cleanPipelineName(req.pipelineName()));
		if (req.pipeline() != null) {
			if (run.getPipelineName() != null && !run.getPipelineName().equals(req.pipeline().name())) {
				throw ValidationException.field("pipeline.name", "Pipeline execution and pipelineName must match");
			}
			run.setPipelineSnapshot(json(pipelines.snapshot(req.projectId(), req.organization().trim(), run.getRunUuid(),
					req.pipeline(), dataset)));
			run.setPipelineName(req.pipeline().name());
		}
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

	/**
	 * Submit with an Idempotency-Key: the same key replays the first response, so a retried submit cannot create a
	 * second run. The run and its response are written in one transaction.
	 */
	public SubmitRunResponse submitIdempotent(SubmitRunRequest req, String user, String idempotencyKey) {
		String requestHash = idempotencyKey == null || idempotencyKey.isBlank() ? null
				: IdempotencyService.fingerprint(user, req);
		try {
			return tx.execute(s -> idempotency.execute(idempotencyKey, "SUBMIT", null, requestHash,
					SubmitRunResponse.class, () -> submit(req, user)));
		} catch (org.springframework.dao.DataIntegrityViolationException e) {
			// A concurrent request with the same key committed first; this transaction (and its run) rolled back.
			if (idempotencyKey == null || idempotencyKey.isBlank()) {
				throw e;
			}
			return idempotency.execute(idempotencyKey, "SUBMIT", null, requestHash, SubmitRunResponse.class, () -> {
				throw e;
			});
		}
	}

	// ---- reads -----------------------------------------------------------

	/**
	 * Runs of a project, newest first. A non-blank {@code pipelineName} returns only the runs started for that pipeline
	 * and ignores the other filters; the Monitor tab uses it to find the pipeline's run.
	 */
	@Transactional(readOnly = true)
	public Page<RunSummary> list(long projectId, RunState state, Long templateId, Long targetId, String pipelineName, int page,
			int size) {
		Pageable pageable = PageRequest.of(Math.max(page, 0), Math.min(Math.max(size, 1), 200));
		Page<TrainingRun> result;
		String pipeline = cleanPipelineName(pipelineName);
		if (pipeline != null) {
			result = runRepository.findByProjectIdAndPipelineNameOrderByQueuedAtDesc(projectId, pipeline, pageable);
		} else if (targetId != null) {
			// One query covers the project, runtime, state and template filters, so each count is exact per runtime.
			result = runRepository.findByProjectIdAndComputeTargetIdFiltered(projectId, targetId, state, templateId, pageable);
		} else if (templateId == null) {
			result = state == null
					? runRepository.findByProjectIdOrderByQueuedAtDesc(projectId, pageable)
					: runRepository.findByProjectIdAndStateOrderByQueuedAtDesc(projectId, state, pageable);
		} else {
			result = state == null
					? runRepository.findByProjectIdAndTemplateIdOrderByQueuedAtDesc(projectId, templateId, pageable)
					: runRepository.findByProjectIdAndTemplateIdAndStateOrderByQueuedAtDesc(projectId, templateId, state, pageable);
		}
		Map<Long, String> names = templateNames(result.getContent());
		return result.map(r -> summary(r, names.get(r.getTemplateId())));
	}

	/** Template names for a page of runs, in one query. */
	Map<Long, String> templateNames(Collection<TrainingRun> runs) {
		Map<Long, String> names = new HashMap<>();
		Set<Long> ids = runs.stream().map(TrainingRun::getTemplateId).collect(Collectors.toSet());
		if (!ids.isEmpty()) {
			templateRepository.findAllById(ids).forEach(t -> names.put(t.getId(), t.getName()));
		}
		return names;
	}

	/**
	 * The caller's run, or 404. Every run-scoped endpoint calls this first, so a run is only visible to its own project.
	 */
	public void assertOwned(String runUuid, long projectId) {
		TrainingRun run = findByUuid(runUuid);
		if (!Long.valueOf(projectId).equals(run.getProjectId())) {
			throw new ResourceNotFoundException("Run not found");
		}
	}

	@Transactional(readOnly = true)
	public TrainingRun findByUuid(String runUuid) {
		return runRepository.findByRunUuid(runUuid)
				.orElseThrow(() -> new ResourceNotFoundException("Run not found"));
	}

	@Transactional(readOnly = true)
	public List<QueueEntry> queue(Long targetId, long callerProject) {
		List<TrainingRun> rows = new ArrayList<>(
				runRepository.findByComputeTargetIdAndStateIn(targetId, List.of(RunState.QUEUED, RunState.ADMITTED, RunState.RUNNING)));
		// Running and admitted runs first (they hold GPUs), then queued runs in admission order: priority DESC, queued_at ASC.
		rows.sort((a, b) -> {
			int byRank = Integer.compare(queueRank(a), queueRank(b));
			if (byRank != 0) {
				return byRank;
			}
			int byPriority = Short.compare(b.getPriority(), a.getPriority());
			return byPriority != 0 ? byPriority : a.getQueuedAt().compareTo(b.getQueuedAt());
		});
		List<QueueEntry> out = new ArrayList<>();
		for (TrainingRun r : rows) {
			// Other projects' runs keep their place in the queue but do not reveal their project.
			Long projectId = Long.valueOf(callerProject).equals(r.getProjectId()) ? r.getProjectId() : null;
			out.add(new QueueEntry(r.getRunUuid(), projectId, RunViews.uiState(r.getState()), gpusOf(r.getResources()),
					r.getPriority(), queuePosition(r), r.getComputeTargetId()));
		}
		return out;
	}

	private static int queueRank(TrainingRun r) {
		return r.getState() == RunState.QUEUED ? 1 : 0;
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

	/**
	 * Admin approval of a run that needs review (training:admin, enforced by USM role mapping on the URL). Moves
	 * NEEDS_REVIEW to SUCCEEDED and records who approved it. Any other state is rejected with 409.
	 */
	public ActionResponse approve(String runUuid, String reason, String user, String idempotencyKey) {
		TrainingRun run = findByUuid(runUuid);
		return idempotency.execute(idempotencyKey, "APPROVE", run.getId(), ActionResponse.class,
				() -> doApprove(runUuid, reason, user));
	}

	private ActionResponse doApprove(String runUuid, String reason, String user) {
		String trimmed = reason == null ? null : reason.trim();
		if (trimmed != null && trimmed.length() > 512) {
			throw new ValidationException("Approval reason must be at most 512 characters");
		}
		ActionResponse response = tx.execute(s -> {
			TrainingRun locked = runRepository.lockByRunUuid(runUuid)
					.orElseThrow(() -> new ResourceNotFoundException("Run not found"));
			lifecycle.approve(locked, user, trimmed == null || trimmed.isEmpty() ? null : trimmed);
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
		if (run.getPipelineSnapshot() != null && "SCRIPT".equals(read(run.getPipelineSnapshot()).path("mode").asText())) {
			throw new InvalidStateTransitionException("Plain Python scripts restart from the beginning. Submit a new run; checkpoint resume requires SDK mode");
		}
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
		RunAttempt attempt = executorAttempt(run, attemptNo);
		String text = executor.logs(targetOf(run), attempt.getExecutorTaskId(), DEFAULT_LOG_TAIL, false);
		return new LogsResponse(runUuid, attempt.getAttemptNo(), text);
	}

	/** The requested attempt (default: the latest) of a run, which must already have an executor task. */
	private RunAttempt executorAttempt(TrainingRun run, Integer attemptNo) {
		RunAttempt attempt = attemptNo == null
				? attemptRepository.findTopByRunIdOrderByAttemptNoDesc(run.getId()).orElse(null)
				: attemptRepository.findByRunIdAndAttemptNo(run.getId(), attemptNo).orElse(null);
		if (attempt == null || attempt.getExecutorTaskId() == null) {
			throw new ResourceNotFoundException("No executor task for this attempt");
		}
		return attempt;
	}

	/** An open executor log stream for one attempt. Closing it closes the connection to the executor. */
	public record LogStream(String runId, int attemptNo, InputStream body) implements Closeable {
		@Override
		public void close() throws IOException {
			body.close();
		}
	}

	/** {@code tail} limited to 1..{@link #MAX_LOG_TAIL}; {@link #DEFAULT_LOG_TAIL} when not given. */
	static int clampLogTail(Integer tail) {
		if (tail == null) {
			return DEFAULT_LOG_TAIL;
		}
		return Math.max(1, Math.min(tail, MAX_LOG_TAIL));
	}

	/**
	 * Opens the live log of a run attempt for streaming (default: the latest attempt). Everything that can fail with
	 * a proper HTTP status (unknown attempt, no pod yet, executor down) happens here, before the caller writes the
	 * first byte of the response. Runs no transaction, so no database connection is held while the stream is open.
	 * The caller owns the returned stream and must close it. The run's project is checked by the caller.
	 */
	public LogStream openLogStream(String runUuid, Integer attemptNo, Integer tail, boolean follow) {
		TrainingRun run = findByUuid(runUuid);
		RunAttempt attempt = executorAttempt(run, attemptNo);
		InputStream body = executor
				.openLogStream(targetOf(run), attempt.getExecutorTaskId(), clampLogTail(tail), follow)
				.orElseThrow(() -> new ResourceNotFoundException("No pod yet for this attempt"));
		return new LogStream(runUuid, attempt.getAttemptNo(), body);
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

	public RunSummary summary(TrainingRun r, String templateName) {
		return new RunSummary(r.getRunUuid(), r.getDisplayName(), r.getProjectId(), r.getTemplateId(), templateName,
				r.getTemplateVersion(), r.getDatasetId(), r.getDatasetVersion(), RunViews.object(mapper, r.getResources()),
				RunViews.uiState(r.getState()), r.getPriority(), r.getCurrentAttempt(), queuePosition(r), r.getQueuedAt(),
				r.getStartedAt(), r.getEndedAt(), r.getFailureReason(), r.getComputeTargetId(), r.getPipelineName());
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

	/**
	 * The compute target for a run submitted with a connection. The connection must belong to the caller's organization.
	 * A connection linked to a target selects it (a computeTargetId sent alongside must match); an unlinked connection
	 * uses the computeTargetId the user picked, or the default target.
	 */
	ComputeTarget targetForConnection(Integer connectionId, Long computeTargetId, String org) {
		if (datasourceRepository.findByIdAndOrganization(connectionId, org) == null) {
			throw ValidationException.field("connectionId", "connection not found in organization " + org);
		}
		ComputeTarget target = targetRepository.findByConnectionId(connectionId).orElse(null);
		if (target == null) {
			return resolveTarget(computeTargetId);
		}
		if (computeTargetId != null && !computeTargetId.equals(target.getId())) {
			throw ValidationException.field("computeTargetId", "does not match the compute target of the selected connection");
		}
		if (!Boolean.TRUE.equals(target.getEnabled())) {
			throw ValidationException.field("connectionId", "the connection's compute target is disabled");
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

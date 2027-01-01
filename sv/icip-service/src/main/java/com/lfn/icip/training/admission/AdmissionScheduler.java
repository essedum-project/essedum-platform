package com.lfn.icip.training.admission;

import java.sql.SQLException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;

import javax.sql.DataSource;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.OptimisticLockingFailureException;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.lfn.icip.training.config.TrainingProperties;
import com.lfn.icip.training.event.RunWebSocketPublisher;
import com.lfn.icip.training.exception.TrainingException.ExecutorUnavailableException;
import com.lfn.icip.training.executor.ExecutorClient;
import com.lfn.icip.training.executor.ExecutorCircuitBreaker;
import com.lfn.icip.training.executor.ExecutorDtos.Capacity;
import com.lfn.icip.training.executor.ExecutorDtos.CreateTaskRequest;
import com.lfn.icip.training.executor.ExecutorDtos.CreateTaskResponse;
import com.lfn.icip.training.executor.ExecutorDtos.Dataset;
import com.lfn.icip.training.model.ComputeTarget;
import com.lfn.icip.training.model.GpuQuota;
import com.lfn.icip.training.model.RunAttempt;
import com.lfn.icip.training.model.RunCheckpoint;
import com.lfn.icip.training.model.TrainingRun;
import com.lfn.icip.training.model.TrainingTemplate;
import com.lfn.icip.training.model.enums.RunState;
import com.lfn.icip.training.model.enums.TargetStatus;
import com.lfn.icip.training.model.enums.TaskState;
import com.lfn.icip.training.repository.ComputeTargetRepository;
import com.lfn.icip.training.repository.GpuQuotaRepository;
import com.lfn.icip.training.repository.RunAttemptRepository;
import com.lfn.icip.training.repository.RunCheckpointRepository;
import com.lfn.icip.training.repository.TrainingRunRepository;
import com.lfn.icip.training.repository.TrainingTemplateRepository;
import com.lfn.icip.training.service.RunLifecycleService;
import com.lfn.icip.training.state.RunStateMachine;
import com.lfn.icip.training.util.TrainingUtil;

import lombok.RequiredArgsConstructor;

/**
 * Per-target admission (MTaaS 4.5). Ordering is the contract:
 * 1. free = capacity(target).freeGpus (cached);
 * 2. used[p] = GPUs of ADMITTED + RUNNING runs of project p on this target;
 * 3. for each QUEUED run by (priority DESC, queued_at ASC): skip it if its project is over quota (others may still
 *    fit); break if it does not fit the free GPUs (head-of-line keeps fairness); otherwise admit it.
 * One replica admits per target at a time (MySQL GET_LOCK); each admission is an optimistic write on row_version.
 */
@Component
@RequiredArgsConstructor
public class AdmissionScheduler {

	private static final Logger log = LoggerFactory.getLogger(AdmissionScheduler.class);

	private final ComputeTargetRepository targetRepository;
	private final TrainingRunRepository runRepository;
	private final TrainingTemplateRepository templateRepository;
	private final GpuQuotaRepository quotaRepository;
	private final RunAttemptRepository attemptRepository;
	private final RunCheckpointRepository checkpointRepository;
	private final RunLifecycleService lifecycle;
	private final ExecutorClient executor;
	private final ExecutorCircuitBreaker breaker;
	private final CapacityCache capacityCache;
	private final DataSource dataSource;
	private final TransactionTemplate tx;
	private final ObjectMapper mapper;
	private final TrainingProperties props;
	private final RunWebSocketPublisher publisher;

	@Value("${icip.container.minio.bucket:aiptest}")
	private String bucket;

	@Value("${icip.container.namespace.training:vibe-training}")
	private String namespace;

	@Value("${icip.pathPrefix:api/aip}")
	private String pathPrefix;

	/** Reservation made in phase 1 and used for the executor call in phase 2. */
	private record Reservation(Long runId, String runUuid, Long attemptId, CreateTaskRequest request) {
	}

	@Scheduled(fixedDelayString = "${essedum.training.admission.interval-ms:5000}",
			initialDelayString = "${essedum.training.admission.initial-delay-ms:10000}")
	public void tick() {
		for (ComputeTarget target : targetRepository.findByEnabledTrueOrderByIdAsc()) {
			try {
				admitTarget(target.getId());
			} catch (Exception e) {
				log.warn("Admission for compute target {} failed: {}", target.getId(), e.getMessage());
			}
		}
	}

	/** Runs one admission pass for a target, if this replica wins the advisory lock. */
	public void admitTarget(Long targetId) throws SQLException {
		Optional<AdvisoryLock> lock = AdvisoryLock.tryAcquire(dataSource, "admit:" + targetId);
		if (lock.isEmpty()) {
			return;
		}
		try (AdvisoryLock held = lock.get()) {
			doAdmit(targetId);
		}
	}

	private void doAdmit(Long targetId) {
		lifecycle.promoteRetryingRuns(targetId);
		ComputeTarget target = targetRepository.findById(targetId).orElse(null);
		if (target == null || target.getStatus() == TargetStatus.UNREACHABLE) {
			return; // unreachable targets hold their runs; they are not failed here
		}
		Capacity capacity;
		try {
			capacity = capacityCache.get(target);
		} catch (ExecutorUnavailableException e) {
			markDegradedIfCircuitOpen(target);
			return;
		}
		int free = capacity.freeGpus() == null ? 0 : capacity.freeGpus();

		Map<Long, Integer> used = new HashMap<>();
		for (TrainingRun r : runRepository.findByComputeTargetIdAndStateIn(targetId,
				List.of(RunState.ADMITTED, RunState.RUNNING, RunState.EVALUATING))) {
			used.merge(r.getProjectId(), gpusOf(r.getResources()), Integer::sum);
		}

		for (TrainingRun candidate : runRepository.findByComputeTargetIdAndStateOrderByPriorityDescQueuedAtAsc(targetId,
				RunState.QUEUED)) {
			int need = gpusOf(candidate.getResources());
			int max = quotaRepository.findByProjectIdAndComputeTargetId(candidate.getProjectId(), targetId)
					.map(GpuQuota::getMaxConcurrentGpus).orElse(0);
			int projectUsed = used.getOrDefault(candidate.getProjectId(), 0);
			if (projectUsed + need > max) {
				continue; // over this project's quota: skip, do not block others
			}
			if (need > free) {
				break; // head-of-line: keep the queue order fair
			}
			try {
				if (admitOne(candidate.getId(), target)) {
					used.merge(candidate.getProjectId(), need, Integer::sum);
					free -= need;
				}
			} catch (ExecutorUnavailableException e) {
				markDegradedIfCircuitOpen(target);
				break;
			}
		}
	}

	/** Phase 1 reserves the run in a transaction; phase 2 calls the executor outside any transaction. */
	private boolean admitOne(Long runId, ComputeTarget target) {
		Reservation reservation;
		try {
			reservation = tx.execute(status -> reserve(runId, target));
		} catch (OptimisticLockingFailureException e) {
			return false; // another writer changed the run; it will be seen on the next tick
		}
		if (reservation == null) {
			return false;
		}
		CreateTaskResponse response;
		try {
			response = executor.createTask(target, reservation.request());
		} catch (ExecutorUnavailableException e) {
			revert(reservation);
			publisher.publishCurrent(reservation.runUuid(), "STATE_CHANGED");
			throw e;
		} catch (IllegalStateException e) {
			// The executor rejected the request (a 4xx). Retrying the same request cannot help, so the run fails.
			failRejected(reservation, e.getMessage());
			publisher.publishCurrent(reservation.runUuid(), "STATE_CHANGED");
			return false;
		}
		tx.executeWithoutResult(status -> {
			RunAttempt attempt = attemptRepository.findById(reservation.attemptId()).orElseThrow();
			attempt.setExecutorTaskId(response.taskId());
			attempt.setState(TaskState.PENDING); // the executor's state is read by RunStatusPoller from now on
			attemptRepository.save(attempt);
		});
		publisher.publishCurrent(reservation.runUuid(), "STATE_CHANGED");
		return true;
	}

	private Reservation reserve(Long runId, ComputeTarget target) {
		TrainingRun run = runRepository.findById(runId).orElse(null);
		if (run == null || run.getState() != RunState.QUEUED) {
			return null;
		}
		TrainingTemplate template = templateRepository.findById(run.getTemplateId()).orElseThrow();
		String token = TrainingUtil.newRunToken();
		RunStateMachine.assertTransition(RunState.QUEUED, RunState.ADMITTED);
		run.setState(RunState.ADMITTED);
		run.setAdmittedAt(TrainingUtil.now());
		run.setCurrentAttempt(run.getCurrentAttempt() + 1);
		run.setCallbackTokenHash(TrainingUtil.sha256Hex(token));

		RunAttempt attempt = new RunAttempt();
		attempt.setRunId(run.getId());
		attempt.setAttemptNo(run.getCurrentAttempt());
		attempt.setState(TaskState.PENDING);
		attempt = attemptRepository.save(attempt);

		runRepository.saveAndFlush(run); // flush now so the optimistic version check happens inside phase 1
		return new Reservation(run.getId(), run.getRunUuid(), attempt.getId(),
				buildRequest(run, template, target, token));
	}

	private void failRejected(Reservation r, String message) {
		tx.executeWithoutResult(status -> {
			TrainingRun run = runRepository.findById(r.runId()).orElse(null);
			if (run == null || run.getState() != RunState.ADMITTED) {
				return;
			}
			RunAttempt attempt = attemptRepository.findById(r.attemptId()).orElseThrow();
			String reason = message == null ? "Executor rejected the request" : message;
			if (reason.length() > 1024) {
				reason = reason.substring(0, 1024);
			}
			attempt.setState(TaskState.FAILED);
			attempt.setExitReason("EXECUTOR_REJECTED");
			attempt.setFailureReason(reason);
			attempt.setEndedAt(TrainingUtil.now());
			attemptRepository.save(attempt);
			run.setState(RunState.FAILED);
			run.setFailureReason(reason);
			run.setCallbackTokenHash(null);
			run.setEndedAt(TrainingUtil.now());
			runRepository.save(run);
		});
	}

	private void revert(Reservation r) {
		tx.executeWithoutResult(status -> {
			TrainingRun run = runRepository.findById(r.runId()).orElse(null);
			if (run == null || run.getState() != RunState.ADMITTED) {
				return;
			}
			run.setState(RunState.QUEUED); // queued_at is untouched, so the run keeps its place
			run.setCallbackTokenHash(null);
			run.setCurrentAttempt(run.getCurrentAttempt() - 1);
			attemptRepository.deleteById(r.attemptId());
			runRepository.save(run);
		});
	}

	private CreateTaskRequest buildRequest(TrainingRun run, TrainingTemplate template, ComputeTarget target, String token) {
		try {
			Map<String, Object> params = mapper.readValue(run.getParams(), new TypeReference<>() {
			});
			Map<String, Object> resources = mapper.readValue(run.getResources(), new TypeReference<>() {
			});
			Map<String, String> nodeSelector = new HashMap<>();
			if (target.getConfig() != null) {
				JsonNode ns = mapper.readTree(target.getConfig()).path("nodeSelector");
				ns.fields().forEachRemaining(e -> nodeSelector.put(e.getKey(), e.getValue().asText()));
			}
			String resumeFrom = null;
			if (run.getResumeCheckpointId() != null) {
				resumeFrom = checkpointRepository.findById(run.getResumeCheckpointId())
						.map(RunCheckpoint::getUri).orElse(null);
			}
			// Contract v1: outputUri is the run's prefix in the bucket; the executor passes it to the pod as ESSEDUM_OUTPUT_URI.
			String outputUri = "s3://" + bucket + "/" + run.getProjectId() + "/" + run.getRunUuid() + "/";
			String callbackUrl = props.getCallbackBaseUrl() + "/" + pathPrefix
					+ "/training/internal/runs/" + run.getRunUuid() + "/events";
			// The template keeps the entrypoint as one string; the executor takes an argv list.
			List<String> entrypoint = template.getEntrypoint() == null || template.getEntrypoint().isBlank()
					? null : List.of(template.getEntrypoint().trim().split("\\s+"));
			var pipeline = run.getPipelineSnapshot() == null ? null : mapper.readValue(run.getPipelineSnapshot(),
					com.lfn.icip.training.dto.TrainingDtos.PipelineSnapshot.class);
			if (pipeline != null) {
				entrypoint = List.of("python", "-m", "essedum_train.pipeline", pipeline.mode(), pipeline.entrypoint());
			}
			return new CreateTaskRequest(run.getRunUuid(), run.getProjectId(), run.getCurrentAttempt(), template.getImage(),
					entrypoint, params, resources, nodeSelector, run.getPriority().intValue(),
					new Dataset(run.getDatasetId(), run.getDatasetVersion()),
					pipeline == null ? null : pipeline.inputUri(), outputUri, resumeFrom, callbackUrl, token, pipeline);
		} catch (Exception e) {
			throw new IllegalStateException("Cannot build executor request for run " + run.getRunUuid(), e);
		}
	}

	private void markDegradedIfCircuitOpen(ComputeTarget target) {
		if (breaker.isOpen(target.getId())) {
			tx.executeWithoutResult(status -> {
				ComputeTarget fresh = targetRepository.findById(target.getId()).orElse(null);
				if (fresh != null && fresh.getStatus() != TargetStatus.DEGRADED) {
					fresh.setStatus(TargetStatus.DEGRADED);
					targetRepository.save(fresh);
				}
			});
		}
	}

	/** GPUs requested by a run, from its resources JSON ({"gpus": N, ...}). */
	int gpusOf(String resourcesJson) {
		try {
			return mapper.readTree(resourcesJson).path("gpus").asInt(0);
		} catch (Exception e) {
			return 0;
		}
	}
}

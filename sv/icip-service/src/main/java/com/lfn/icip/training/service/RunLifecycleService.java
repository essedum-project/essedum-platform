package com.lfn.icip.training.service;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Locale;
import java.util.Optional;
import java.util.UUID;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.lfn.icip.training.model.RunAttempt;
import com.lfn.icip.training.model.TrainingRunEvent;
import com.lfn.icip.training.model.RunCheckpoint;
import com.lfn.icip.training.model.TrainingRun;
import com.lfn.icip.training.model.TrainingRunEvent;
import com.lfn.icip.training.model.TrainingTemplate;
import com.lfn.icip.training.model.enums.FailureType;
import com.lfn.icip.training.model.enums.RunState;
import com.lfn.icip.training.model.enums.TaskState;
import com.lfn.icip.training.repository.ComputeTargetRepository;
import com.lfn.icip.training.repository.RunAttemptRepository;
import com.lfn.icip.training.repository.RunCheckpointRepository;
import com.lfn.icip.training.repository.TrainingRunEventRepository;
import com.lfn.icip.training.repository.TrainingRunRepository;
import com.lfn.icip.training.repository.TrainingTemplateRepository;
import com.lfn.icip.training.state.RunStateMachine;
import com.lfn.icip.training.util.TrainingUtil;

import lombok.RequiredArgsConstructor;

/**
 * Single writer for run and attempt lifecycle. Callers (event ingestion, status poller, reconciler, admission)
 * pass an entity already locked by the caller's transaction; every change goes through {@link RunStateMachine}.
 */
@Service
@RequiredArgsConstructor
public class RunLifecycleService {

	private static final Logger log = LoggerFactory.getLogger(RunLifecycleService.class);
	/** Event type written only by {@link #approve}; the SDK ingestor rejects unknown types, so it cannot be spoofed. */
	static final String APPROVED_EVENT = "APPROVED";

	private final TrainingRunRepository runRepository;
	private final RunAttemptRepository attemptRepository;
	private final RunCheckpointRepository checkpointRepository;
	private final TrainingTemplateRepository templateRepository;
	private final ComputeTargetRepository targetRepository;
	private final TrainingRunEventRepository eventRepository;
	private final ObjectMapper mapper;

	/** Retry policy as stored on the template, with defaults applied. */
	public record RetryPolicy(int maxAttempts, List<Long> backoffSeconds, String oomAction) {
	}

	public RetryPolicy policyOf(TrainingTemplate template) {
		int maxAttempts = 3;
		List<Long> backoff = List.of(30L, 60L, 120L);
		String oomAction = null;
		if (template != null && template.getRetryPolicy() != null) {
			try {
				JsonNode p = mapper.readTree(template.getRetryPolicy());
				maxAttempts = p.path("maxAttempts").asInt(maxAttempts);
				if (p.has("backoffSeconds") && p.get("backoffSeconds").isArray()) {
					backoff = mapper.convertValue(p.get("backoffSeconds"), new TypeReference<List<Long>>() {
					});
				}
				oomAction = p.path("oomAction").isMissingNode() ? null : p.path("oomAction").asText(null);
			} catch (Exception e) {
				log.warn("Invalid retry_policy on template {}, using defaults", template.getId());
			}
		}
		return new RetryPolicy(maxAttempts, backoff, oomAction);
	}

	/** RETRYING -> QUEUED once the backoff after the last attempt has elapsed. The run keeps its original queued_at. */
	@Transactional
	public void promoteRetryingRuns(Long targetId) {
		LocalDateTime now = TrainingUtil.now();
		for (TrainingRun run : runRepository.findByComputeTargetIdAndStateIn(targetId, List.of(RunState.RETRYING))) {
			Optional<RunAttempt> last = attemptRepository.findTopByRunIdOrderByAttemptNoDesc(run.getId());
			if (last.isEmpty() || last.get().getEndedAt() == null) {
				continue;
			}
			RetryPolicy policy = policyOf(templateOf(run));
			int idx = Math.min(Math.max(last.get().getAttemptNo() - 1, 0), policy.backoffSeconds().size() - 1);
			long backoff = policy.backoffSeconds().isEmpty() ? 0 : policy.backoffSeconds().get(idx);
			if (!last.get().getEndedAt().plusSeconds(backoff).isAfter(now)) {
				move(run, RunState.QUEUED);
			}
		}
	}

	/**
	 * Applies an executor status (or an SDK STATE_CHANGED payload, which may use either vocabulary) to a locked run.
	 * Terminal runs are never regressed.
	 */
	public void applyExecutorStatus(TrainingRun run, String state, String failureClass, String reason, String message) {
		if (RunStateMachine.isTerminal(run.getState())) {
			return;
		}
		Optional<RunAttempt> maybe = attemptRepository.findTopByRunIdOrderByAttemptNoDesc(run.getId());
		if (maybe.isEmpty()) {
			return;
		}
		RunAttempt attempt = maybe.get();
		TaskState task = TaskState.fromExecutor(state);
		switch (task) {
			case RUNNING -> {
				if (run.getState() == RunState.ADMITTED) {
					move(run, RunState.RUNNING);
				}
				attempt.setState(TaskState.RUNNING);
				if (attempt.getStartedAt() == null) {
					attempt.setStartedAt(TrainingUtil.now());
				}
				if (run.getStartedAt() == null) {
					run.setStartedAt(TrainingUtil.now());
				}
			}
			case SUCCEEDED -> {
				if (run.getState() == RunState.ADMITTED) {
					move(run, RunState.RUNNING);
				}
				endAttempt(run, attempt, TaskState.SUCCEEDED, null, null);
				move(run, RunState.EVALUATING);
				completeEvaluation(run);
			}
			case CANCELLED -> {
				endAttempt(run, attempt, TaskState.CANCELLED, "CANCELLED", message);
				move(run, RunState.CANCELLED);
				run.setEndedAt(TrainingUtil.now());
			}
			case FAILED -> {
				boolean permanent = normalise(state).equals("FAILED_PERMANENT")
						|| normalise(failureClass).equals("FAILED_PERMANENT");
				if (!permanent) {
					handleRetryable(run, attempt, parseFailure(failureClass), message);
				} else if ("EvaluationGateFailed".equals(reason)) {
					// Design: exit 43 = evaluation gate failed. The run goes to NEEDS_REVIEW, not FAILED.
					if (run.getState() == RunState.ADMITTED) {
						move(run, RunState.RUNNING);
					}
					move(run, RunState.EVALUATING);
					endAttempt(run, attempt, TaskState.FAILED, "EVAL_GATE_FAILED", message);
					run.setFailureReason(truncate(message));
					move(run, RunState.NEEDS_REVIEW);
				} else {
					endAttempt(run, attempt, TaskState.FAILED, FailureType.FAILED_PERMANENT.name(), message);
					run.setFailureReason(truncate(message));
					move(run, RunState.FAILED);
					run.setEndedAt(TrainingUtil.now());
				}
			}
			default -> {
				// PENDING / PREPARING: the attempt is still being set up; nothing to change.
			}
		}
	}

	/**
	 * Design: a run whose training finished is SUCCEEDED only when its evaluation gates pass. Otherwise it goes to
	 * NEEDS_REVIEW, where a user with training:admin decides.
	 */
	void completeEvaluation(TrainingRun run) {
		if (gatesPassed(run)) {
			move(run, RunState.SUCCEEDED);
		} else {
			run.setFailureReason("Evaluation gate not passed");
			move(run, RunState.NEEDS_REVIEW);
		}
		run.setEndedAt(TrainingUtil.now());
	}

	/** No gates on the template: pass. Otherwise the latest EVALUATION event must say passed=true; no result counts as not passed. */
	public boolean gatesPassed(TrainingRun run) {
		TrainingTemplate template = templateOf(run);
		if (template == null || template.getEvalGates() == null || template.getEvalGates().isBlank()) {
			return true;
		}
		Optional<TrainingRunEvent> evaluation = eventRepository.findTopByRunIdAndTypeOrderBySequenceDesc(run.getId(), "EVALUATION");
		if (evaluation.isEmpty() || evaluation.get().getPayload() == null) {
			return false;
		}
		try {
			return mapper.readTree(evaluation.get().getPayload()).path("passed").asBoolean(false);
		} catch (Exception e) {
			return false;
		}
	}

	/** /** Operator stop: closes the open attempt (if any) and moves the run to CANCELLED. Valid from QUEUED, ADMITTED, RUNNING, RETRYING. */
	public void cancel(TrainingRun run) {
		attemptRepository.findTopByRunIdOrderByAttemptNoDesc(run.getId())
				.filter(a -> a.getEndedAt() == null)
				.ifPresent(a -> endAttempt(run, a, TaskState.CANCELLED, "CANCELLED", "Stopped by user"));
		move(run, RunState.CANCELLED);
		run.setEndedAt(TrainingUtil.now());
	}

	/**
	 * Admin approval (training:admin): NEEDS_REVIEW -> SUCCEEDED. The approval is recorded as an APPROVED event so the
	 * audit trail shows who approved and why, and so promotion can see that the gate was overridden on purpose.
	 * {@link RunStateMachine} rejects this for any state other than NEEDS_REVIEW.
	 */
	public void approve(TrainingRun run, String user, String reason) {
		move(run, RunState.SUCCEEDED);
		ObjectNode payload = mapper.createObjectNode();
		payload.put("user", user);
		payload.put("reason", reason);
		TrainingRunEvent event = new TrainingRunEvent();
		event.setRunId(run.getId());
		event.setSequence(eventRepository.findTopByRunIdOrderBySequenceDesc(run.getId()).map(e -> e.getSequence() + 1).orElse(1L));
		event.setType(APPROVED_EVENT);
		event.setPayload(payload.toString());
		event.setIdempotencyKey("approve:" + run.getRunUuid() + ":" + UUID.randomUUID());
		event.setTs(TrainingUtil.now());
		eventRepository.save(event);
	}

	/** Executor says the Job is gone (reconciler): treated as a retryable failure. */
	public void handleJobGone(TrainingRun run) {
		if (RunStateMachine.isTerminal(run.getState())) {
			return;
		}
		attemptRepository.findTopByRunIdOrderByAttemptNoDesc(run.getId())
				.ifPresent(a -> handleRetryable(run, a, FailureType.FAILED_RETRYABLE, "Executor job not found"));
	}

	private void handleRetryable(TrainingRun run, RunAttempt attempt, FailureType ft, String message) {
		endAttempt(run, attempt, TaskState.FAILED, ft.name(), message);
		TrainingTemplate template = templateOf(run);
		RetryPolicy policy = policyOf(template);
		if (run.getCurrentAttempt() >= policy.maxAttempts()) {
			run.setFailureReason(truncate("Attempts exhausted (" + policy.maxAttempts() + "): " + message));
			move(run, RunState.FAILED);
			run.setEndedAt(TrainingUtil.now());
			return;
		}
		if (ft == FailureType.OOM && "REDUCE_BATCH".equals(policy.oomAction())) {
			reduceBatchSize(run);
		}
		boolean script = false;
		if (run.getPipelineSnapshot() != null) {
			try {
				script = "SCRIPT".equals(mapper.readTree(run.getPipelineSnapshot()).path("mode").asText());
			} catch (JsonProcessingException e) {
				throw new IllegalStateException("Invalid pipeline snapshot on run " + run.getRunUuid(), e);
			}
		}
		if (script) {
			run.setResumeCheckpointId(null);
		} else {
			checkpointRepository.findTopByRunIdAndDeletedAtIsNullOrderByGlobalStepDesc(run.getId())
					.map(RunCheckpoint::getId)
					.ifPresent(run::setResumeCheckpointId);
		}
		run.setFailureReason(truncate(message));
		move(run, RunState.RETRYING);
	}

	private void endAttempt(TrainingRun run, RunAttempt attempt, TaskState state, String exitReason, String failureReason) {
		attempt.setState(state);
		attempt.setExitReason(exitReason);
		attempt.setFailureReason(truncate(failureReason));
		attempt.setEndedAt(TrainingUtil.now());
		run.setCallbackTokenHash(null); // per-run token is revoked when the attempt ends
		attemptRepository.save(attempt);
	}

	/** Moves the run, enforcing the transition table. */
	public void move(TrainingRun run, RunState to) {
		RunStateMachine.assertTransition(run.getState(), to);
		run.setState(to);
		runRepository.save(run);
	}

	private void reduceBatchSize(TrainingRun run) {
		try {
			ObjectNode params = (ObjectNode) mapper.readTree(run.getParams());
			JsonNode batch = params.get("batch_size");
			if (batch != null && batch.isIntegralNumber()) {
				params.put("batch_size", Math.max(1, batch.asInt() / 2));
				run.setParams(mapper.writeValueAsString(params));
			}
		} catch (Exception e) {
			log.warn("Could not reduce batch_size for run {}", run.getRunUuid());
		}
	}

	private TrainingTemplate templateOf(TrainingRun run) {
		return templateRepository.findById(run.getTemplateId()).orElse(null);
	}

	private static String normalise(String raw) {
		return raw == null ? "" : raw.trim().toUpperCase(Locale.ROOT);
	}

	private static FailureType parseFailure(String raw) {
		if (raw == null || raw.isBlank()) {
			return FailureType.FAILED_RETRYABLE;
		}
		try {
			return FailureType.valueOf(raw.trim().toUpperCase());
		} catch (IllegalArgumentException e) {
			return FailureType.FAILED_RETRYABLE;
		}
	}

	private static String truncate(String s) {
		if (s == null) {
			return null;
		}
		return s.length() <= 1024 ? s : s.substring(0, 1024);
	}
}

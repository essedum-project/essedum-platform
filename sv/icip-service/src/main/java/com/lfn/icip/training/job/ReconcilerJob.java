package com.lfn.icip.training.job;

import java.time.Duration;
import java.time.Instant;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

import com.lfn.icip.training.config.TrainingProperties;
import com.lfn.icip.training.event.RunWebSocketPublisher;
import com.lfn.icip.training.executor.ExecutorClient;
import com.lfn.icip.training.executor.ExecutorDtos.TaskSummary;
import com.lfn.icip.training.model.ComputeTarget;
import com.lfn.icip.training.model.RunAttempt;
import com.lfn.icip.training.model.TrainingRun;
import com.lfn.icip.training.model.TrainingRunEvent;
import com.lfn.icip.training.model.enums.RunState;
import com.lfn.icip.training.model.enums.TargetStatus;
import com.lfn.icip.training.repository.ComputeTargetRepository;
import com.lfn.icip.training.repository.RunAttemptRepository;
import com.lfn.icip.training.repository.TrainingRunEventRepository;
import com.lfn.icip.training.repository.TrainingRunRepository;
import com.lfn.icip.training.service.RunLifecycleService;
import com.lfn.icip.training.util.TrainingUtil;

import lombok.RequiredArgsConstructor;

/**
 * Reconciler (MTaaS 4.11).
 * - reconcile(): a run that is ADMITTED/RUNNING with no update for the stale window is checked against the executor;
 *   a missing Job is treated as FAILED_RETRYABLE. Runs on unreachable targets are held, not failed.
 * - sweepOrphans(): a Job whose run is no longer active (stopped, finished, superseded attempt, or unknown) is deleted,
 *   so it cannot keep holding GPUs. Jobs younger than the grace period are skipped, because the executor may have
 *   created the Job before ICIP stored its task id.
 */
@Component
@RequiredArgsConstructor
public class ReconcilerJob {

	private static final Logger log = LoggerFactory.getLogger(ReconcilerJob.class);
	static final Duration ORPHAN_GRACE = Duration.ofMinutes(2);

	private final TrainingRunRepository runRepository;
	private final TrainingRunEventRepository eventRepository;
	private final RunAttemptRepository attemptRepository;
	private final ComputeTargetRepository targetRepository;
	private final ExecutorClient executor;
	private final RunLifecycleService lifecycle;
	private final RunWebSocketPublisher publisher;
	private final TransactionTemplate tx;
	private final TrainingProperties props;

	@Scheduled(fixedDelayString = "${essedum.training.reconciler.interval-ms:60000}",
			initialDelayString = "${essedum.training.reconciler.initial-delay-ms:30000}")
	public void reconcile() {
		LocalDateTime cutoff = TrainingUtil.now().minus(props.getReconciler().getStaleAfter());
		for (TrainingRun run : runRepository.findByStateIn(List.of(RunState.ADMITTED, RunState.RUNNING))) {
			try {
				LocalDateTime lastSeen = eventRepository.findTopByRunIdOrderBySequenceDesc(run.getId())
						.map(TrainingRunEvent::getTs).orElse(run.getAdmittedAt());
				if (lastSeen == null || lastSeen.isAfter(cutoff)) {
					continue;
				}
				ComputeTarget target = targetRepository.findById(run.getComputeTargetId()).orElse(null);
				if (target == null || target.getStatus() == TargetStatus.UNREACHABLE) {
					continue; // held until the target returns or an admin acts
				}
				Optional<RunAttempt> attempt = attemptRepository.findTopByRunIdOrderByAttemptNoDesc(run.getId());
				if (attempt.isEmpty() || attempt.get().getExecutorTaskId() == null) {
					continue;
				}
				if (executor.getStatus(target, attempt.get().getExecutorTaskId()).isEmpty()) {
					String uuid = run.getRunUuid();
					Boolean changed = tx.execute(s -> {
						TrainingRun locked = runRepository.lockByRunUuid(uuid).orElse(null);
						if (locked == null) {
							return false;
						}
						RunState from = locked.getState();
						lifecycle.handleJobGone(locked);
						return locked.getState() != from;
					});
					if (Boolean.TRUE.equals(changed)) {
						publisher.publishCurrent(uuid, "STATE_CHANGED");
					}
				}
			} catch (RuntimeException e) {
				log.debug("Reconcile of run {} skipped: {}", run.getRunUuid(), e.getMessage());
			}
		}
	}

	@Scheduled(fixedDelayString = "${essedum.training.orphan-sweep.interval-ms:300000}",
			initialDelayString = "${essedum.training.orphan-sweep.initial-delay-ms:90000}")
	public void sweepOrphans() {
		Instant cutoff = Instant.now().minus(ORPHAN_GRACE);
		for (ComputeTarget target : targetRepository.findAll()) {
			if (target.getStatus() == TargetStatus.UNREACHABLE) {
				continue;
			}
			List<TaskSummary> tasks;
			try {
				tasks = executor.listTasks(target);
			} catch (RuntimeException e) {
				log.debug("Orphan sweep skipped for target {}: {}", target.getId(), e.getMessage());
				continue;
			}
			for (TaskSummary task : tasks) {
				try {
					if (task.createdAt() == null || task.createdAt().isAfter(cutoff)) {
						continue;
					}
					if (isActiveAttempt(task)) {
						continue;
					}
					executor.stopTask(target, task.taskId());
					log.info("Deleted orphan job {} (run {}, attempt {}): run is no longer active",
							task.taskId(), task.runId(), task.attempt());
				} catch (RuntimeException e) {
					log.debug("Orphan check for job {} skipped: {}", task.taskId(), e.getMessage());
				}
			}
		}
	}

	/** True when the job belongs to the run's current attempt and the run is still holding GPUs. */
	private boolean isActiveAttempt(TaskSummary task) {
		if (task.runId() == null) {
			return false;
		}
		Optional<TrainingRun> run = runRepository.findByRunUuid(task.runId());
		return run.isPresent()
				&& (run.get().getState() == RunState.ADMITTED || run.get().getState() == RunState.RUNNING
					|| run.get().getState() == RunState.EVALUATING)
				&& task.attempt() != null
				&& task.attempt().equals(run.get().getCurrentAttempt());
	}
}

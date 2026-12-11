package com.lfn.icip.training.job;

import java.util.List;
import java.util.Optional;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

import com.lfn.icip.training.event.RunWebSocketPublisher;
import com.lfn.icip.training.executor.ExecutorClient;
import com.lfn.icip.training.executor.ExecutorDtos.StatusResponse;
import com.lfn.icip.training.model.ComputeTarget;
import com.lfn.icip.training.model.RunAttempt;
import com.lfn.icip.training.model.TrainingRun;
import com.lfn.icip.training.model.enums.RunState;
import com.lfn.icip.training.repository.ComputeTargetRepository;
import com.lfn.icip.training.repository.RunAttemptRepository;
import com.lfn.icip.training.repository.TrainingRunRepository;
import com.lfn.icip.training.service.RunLifecycleService;

import lombok.RequiredArgsConstructor;

/**
 * Polls GET /training/runs/{taskId}/status for ADMITTED / RUNNING attempts (MTaaS 4.7). Complements the push events, so a
 * lost callback never strands a run. Calls to the executor happen outside any transaction.
 */
@Component
@RequiredArgsConstructor
public class RunStatusPoller {

	private static final Logger log = LoggerFactory.getLogger(RunStatusPoller.class);

	private final TrainingRunRepository runRepository;
	private final RunAttemptRepository attemptRepository;
	private final ComputeTargetRepository targetRepository;
	private final ExecutorClient executor;
	private final RunLifecycleService lifecycle;
	private final RunWebSocketPublisher publisher;
	private final TransactionTemplate tx;

	@Scheduled(fixedDelayString = "${essedum.training.poller.interval-ms:10000}",
			initialDelayString = "${essedum.training.poller.initial-delay-ms:15000}")
	public void poll() {
		List<Long> activeRunIds = runRepository.findByStateIn(List.of(RunState.ADMITTED, RunState.RUNNING))
				.stream().map(TrainingRun::getId).toList();
		for (Long runId : activeRunIds) {
			try {
				pollOne(runId);
			} catch (RuntimeException e) {
				log.debug("Status poll for run {} skipped: {}", runId, e.getMessage());
			}
		}
	}

	private void pollOne(Long runId) {
		TrainingRun run = runRepository.findById(runId).orElse(null);
		if (run == null) {
			return;
		}
		Optional<RunAttempt> attempt = attemptRepository.findTopByRunIdOrderByAttemptNoDesc(runId);
		if (attempt.isEmpty() || attempt.get().getExecutorTaskId() == null) {
			return;
		}
		ComputeTarget target = targetRepository.findById(run.getComputeTargetId()).orElse(null);
		if (target == null) {
			return;
		}
		Optional<StatusResponse> task = executor.getStatus(target, attempt.get().getExecutorTaskId());
		String uuid = run.getRunUuid();
		RunState before = run.getState();
		Boolean changed = tx.execute(status -> {
			TrainingRun locked = runRepository.lockByRunUuid(uuid).orElse(null);
			if (locked == null) {
				return false;
			}
			RunState from = locked.getState();
			if (task.isEmpty()) {
				lifecycle.handleJobGone(locked);
			} else {
				StatusResponse t = task.get();
				lifecycle.applyExecutorStatus(locked, t.state(), t.failureClass(), t.reason(),
						t.reason() == null ? t.state() : t.reason());
			}
			return locked.getState() != from;
		});
		if (Boolean.TRUE.equals(changed)) {
			publisher.publishCurrent(uuid, "STATE_CHANGED");
		}
		if (before == null) {
			log.debug("Run {} had no state", uuid);
		}
	}
}

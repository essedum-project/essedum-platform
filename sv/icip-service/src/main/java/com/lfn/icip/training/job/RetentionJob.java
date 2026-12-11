package com.lfn.icip.training.job;

import java.util.List;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

import com.lfn.icip.training.config.TrainingProperties;
import com.lfn.icip.training.model.RunCheckpoint;
import com.lfn.icip.training.model.TrainingRun;
import com.lfn.icip.training.model.enums.RunState;
import com.lfn.icip.training.repository.RunCheckpointRepository;
import com.lfn.icip.training.repository.TrainingRunRepository;
import com.lfn.icip.training.util.TrainingUtil;

import lombok.RequiredArgsConstructor;

/**
 * Nightly checkpoint retention (MTaaS 4.9). Keeps the newest N, the best, and the final checkpoint; the rest get
 * deleted_at. Object-store deletion is not wired yet (no MinIO delete client in ICIP); the rows are marked only.
 */
@Component
@RequiredArgsConstructor
public class RetentionJob {

	private static final Logger log = LoggerFactory.getLogger(RetentionJob.class);

	private final TrainingRunRepository runRepository;
	private final RunCheckpointRepository checkpointRepository;
	private final TransactionTemplate tx;
	private final TrainingProperties props;

	@Scheduled(cron = "${essedum.training.retention.cron:0 15 2 * * *}")
	public void retain() {
		int keep = Math.max(1, props.getCheckpoint().getKeepLast());
		List<TrainingRun> runs = runRepository.findByStateIn(
				List.of(RunState.SUCCEEDED, RunState.FAILED, RunState.CANCELLED, RunState.NEEDS_REVIEW));
		for (TrainingRun run : runs) {
			try {
				tx.executeWithoutResult(s -> {
					List<RunCheckpoint> ordered = checkpointRepository.findByRunIdOrderByGlobalStepDesc(run.getId());
					for (int i = 0; i < ordered.size(); i++) {
						RunCheckpoint c = ordered.get(i);
						boolean keepIt = i < keep || Boolean.TRUE.equals(c.getBest());
						if (!keepIt && c.getDeletedAt() == null) {
							c.setDeletedAt(TrainingUtil.now());
							checkpointRepository.save(c);
						}
					}
				});
			} catch (RuntimeException e) {
				log.warn("Retention for run {} failed: {}", run.getRunUuid(), e.getMessage());
			}
		}
	}
}

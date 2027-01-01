package com.lfn.icip.training.job;

import java.time.LocalDateTime;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

import com.lfn.icip.training.admission.CapacityCache;
import com.lfn.icip.training.config.TrainingProperties;
import com.lfn.icip.training.executor.ExecutorCircuitBreaker;
import com.lfn.icip.training.executor.ExecutorClient;
import com.lfn.icip.training.model.ComputeTarget;
import com.lfn.icip.training.model.enums.TargetStatus;
import com.lfn.icip.training.repository.ComputeTargetRepository;
import com.lfn.icip.training.util.TrainingUtil;

import lombok.RequiredArgsConstructor;

/**
 * Every 5 min: /health and /capacity per enabled target (MTaaS 4.6). A target is UNREACHABLE only after it has
 * been unhealthy for longer than the unreachable window; DEGRADED while the executor circuit is open.
 */
@Component
@RequiredArgsConstructor
public class ComputeTargetHealthJob {

	private static final Logger log = LoggerFactory.getLogger(ComputeTargetHealthJob.class);

	private final ComputeTargetRepository targetRepository;
	private final ExecutorClient executor;
	private final ExecutorCircuitBreaker breaker;
	private final CapacityCache capacityCache;
	private final TransactionTemplate tx;
	private final TrainingProperties props;

	@Scheduled(fixedDelayString = "${essedum.training.health.interval-ms:300000}",
			initialDelayString = "${essedum.training.health.initial-delay-ms:20000}")
	public void check() {
		for (ComputeTarget t : targetRepository.findByEnabledTrueOrderByIdAsc()) {
			try {
				boolean healthy = executor.health(t);
				if (healthy) {
					capacityCache.evict(t.getId());
					capacityCache.get(t);
				}
				LocalDateTime now = TrainingUtil.now();
				tx.executeWithoutResult(s -> {
					ComputeTarget fresh = targetRepository.findById(t.getId()).orElse(null);
					if (fresh == null) {
						return;
					}
					if (healthy) {
						fresh.setLastCheckedAt(now);
						fresh.setStatus(breaker.isOpen(t.getId()) ? TargetStatus.DEGRADED : TargetStatus.HEALTHY);
					} else if (fresh.getLastCheckedAt() == null
							|| fresh.getLastCheckedAt().plus(props.getUnreachableAfter()).isBefore(now)) {
						fresh.setStatus(TargetStatus.UNREACHABLE);
					}
					targetRepository.save(fresh);
				});
			} catch (RuntimeException e) {
				log.warn("Health check for compute target {} failed: {}", t.getId(), e.getMessage());
			}
		}
	}
}

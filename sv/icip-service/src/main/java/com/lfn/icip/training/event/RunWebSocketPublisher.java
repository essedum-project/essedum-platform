package com.lfn.icip.training.event;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.messaging.simp.SimpMessagingTemplate;
import org.springframework.stereotype.Component;

import com.lfn.icip.training.dto.TrainingDtos.RealtimeMessage;
import com.lfn.icip.training.service.DeploymentViews;
import com.lfn.icip.training.repository.TrainingRunRepository;
import com.lfn.icip.training.util.TrainingUtil;

import lombok.RequiredArgsConstructor;

/**
 * Publishes run changes on the existing ICIP STOMP broker: /topic/training/deployments/{deploymentId}.
 * The version is the run's row_version so the FE can drop out-of-order messages. Never throws into callers.
 */
@Component
@RequiredArgsConstructor
public class RunWebSocketPublisher {

	private static final Logger log = LoggerFactory.getLogger(RunWebSocketPublisher.class);

	private final SimpMessagingTemplate template;
	private final TrainingRunRepository runRepository;

	public static String destination(String deploymentId) {
		return "/topic/training/deployments/" + deploymentId;
	}

	/** Publishes the committed state of the run. Call after the transaction that changed it has committed. */
	public void publishCurrent(String runUuid, String type) {
		try {
			runRepository.findByRunUuid(runUuid).ifPresent(run -> template.convertAndSend(destination(runUuid),
					new RealtimeMessage(runUuid, type, DeploymentViews.state(run.getState().name()), run.getRowVersion(),
							DeploymentViews.iso(TrainingUtil.now()))));
		} catch (RuntimeException e) {
			log.warn("Could not publish training update for run {}: {}", runUuid, e.getMessage());
		}
	}
}

package com.lfn.icip.training.dto;

import java.util.List;

import com.fasterxml.jackson.annotation.JsonInclude;

/**
 * Deployment monitor contract, using the field names of the front-end models
 * (shared-lib deployment-monitor.models.ts). Timestamps are ISO-8601 UTC strings ending in Z.
 */
public final class DeploymentDtos {

	private DeploymentDtos() {
	}

	/** One step: name, and state PENDING | RUNNING | DONE | FAILED. */
	public record DeploymentStep(String name, String state) {
	}

	/** Registration: state PENDING | REGISTERING | REGISTERED | FAILED. modelId is a string. */
	public record DeploymentRegistration(String state, String modelId, String failureReason) {
	}

	/** GET /deployments/{id}. state is DEPLOYING | RUNNING | STOPPING | STOPPED | COMPLETED | FAILED. */
	public record DeploymentStatus(String deploymentId, String state, String message, String startedAt, String finishedAt,
			String failureReason, List<DeploymentStep> steps, DeploymentRegistration registration, List<String> allowedActions,
			Long version) {
	}

	/** An event the monitor shows: STATE_CHANGED (with state) or METRIC (with name and value). */
	@JsonInclude(JsonInclude.Include.NON_NULL)
	public record DeploymentEvent(Long sequence, String type, String state, String name, Double value, String timestamp) {
	}

	public record DeploymentEvents(List<DeploymentEvent> events, Long latestSequence) {
	}

	public record DeploymentMetricPoint(Long step, Double value, String timestamp) {
	}

	public record DeploymentMetricSeries(String name, String unit, List<DeploymentMetricPoint> points) {
	}

	/** checkpointId is a string, as the front end sends it back on resume. */
	public record DeploymentCheckpoint(String checkpointId, Long step, String createdAt, Boolean valid) {
	}

	public record DeploymentCheckpoints(List<DeploymentCheckpoint> checkpoints) {
	}

	/** Response of stop, resume and registration retry (202). */
	@JsonInclude(JsonInclude.Include.NON_NULL)
	public record DeploymentOperation(String operationId, String deploymentId, String state, Integer attempt, Long version,
			DeploymentRegistration registration) {
	}

	/** Resume body: {"checkpointId": "2"}. Optional; without it the newest valid checkpoint is used. */
	public record DeploymentResumeRequest(String checkpointId) {
	}
}

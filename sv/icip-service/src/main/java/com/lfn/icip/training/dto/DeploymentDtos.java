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

	/** Registration: state PENDING | REGISTERING | REGISTERED | FAILED. modelId is a string, modelName is the model's name. */
	public record DeploymentRegistration(String state, String modelId, String modelName, String failureReason) {

		public DeploymentRegistration(String state, String modelId, String failureReason) {
			this(state, modelId, null, failureReason);
		}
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

	/**
	 * unsupportedReason is set when checkpoints cannot be tracked for this deployment (for example a container
	 * deployment with no training run). Null when checkpoints are tracked, even if the list is empty.
	 */
	public record DeploymentCheckpoints(List<DeploymentCheckpoint> checkpoints, String unsupportedReason) {

		public DeploymentCheckpoints(List<DeploymentCheckpoint> checkpoints) {
			this(checkpoints, null);
		}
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

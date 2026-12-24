package com.lfn.icip.training.dto;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.databind.JsonNode;
import com.lfn.icip.training.model.enums.*;

/** Request and response contracts for the training REST API and the executor event envelope. */
public final class TrainingDtos {

	private TrainingDtos() {
	}

	// ---- templates -------------------------------------------------------
	public record TemplateRequest(Long projectId, String name, Framework framework, String image, String entrypoint,
			Map<String, Object> paramSchema, Map<String, Object> workflowDef, Map<String, Object> defaultResources,
			Map<String, Object> evalGates, Map<String, Object> retryPolicy, String description, List<String> tags) {
	}

	/** A template version as the UI reads it. {@code enabled} is the template's active flag. */
	public record TemplateView(Long id, String name, Integer version, Framework framework, String image, String entrypoint,
			Long projectId, String createdBy, LocalDateTime createdAt, Boolean enabled, String description, List<String> tags,
			JsonNode paramSchema, JsonNode defaultResources, JsonNode evalGates, JsonNode retryPolicy) {
	}

	// ---- runs ------------------------------------------------------------
	public record SubmitRunRequest(Long projectId, Long templateId, Long computeTargetId, String datasetId,
			String datasetVersion, Map<String, Object> params, Map<String, Object> resources, Integer priority,
			String displayName, DatasetRef dataset, Integer templateVersion, String organization, Integer connectionId,
			String pipelineName, PipelineExecution pipeline) {
		public SubmitRunRequest(Long projectId, Long templateId, Long computeTargetId, String datasetId,
				String datasetVersion, Map<String, Object> params, Map<String, Object> resources, Integer priority,
				String displayName, DatasetRef dataset, Integer templateVersion, String organization, Integer connectionId,
				String pipelineName) {
			this(projectId, templateId, computeTargetId, datasetId, datasetVersion, params, resources, priority,
					displayName, dataset, templateVersion, organization, connectionId, pipelineName, null);
		}
	}

	public record PipelineExecution(String name, String entrypoint, String mode, String datasetUri) {
	}

	public record PipelineOption(String name, String alias, List<String> files, Map<String, Object> settings) {
	}

	public record PipelineSnapshot(String name, String entrypoint, String mode, String codeUri, String inputUri,
			String datasetFile) {
	}

	/** Nested form sent by the MTaaS front end: {"dataset": {"id": ..., "version": ...}}. Flat datasetId/datasetVersion win when both are sent. */
	public record DatasetRef(String id, String version) {
	}

	@JsonInclude(JsonInclude.Include.NON_NULL)
	public record SubmitRunResponse(String runId, RunState state, Integer queuePosition, Integer priority) {
	}

	/**
	 * One row of the run list. {@code state} is the UI vocabulary (EVALUATING is shown as RUNNING).
	 * {@code queuePosition} is set only for QUEUED runs. {@code computeTargetId} is the runtime the run is on.
	 * {@code pipelineName} is the agent pipeline the run was started for, or null.
	 */
	public record RunSummary(String runId, String displayName, Long projectId, Long templateId, String templateName,
			Integer templateVersion, String datasetId, String datasetVersion, Map<String, Object> resources, String state,
			Short priority, Integer currentAttempt, Integer queuePosition, LocalDateTime createdAt, LocalDateTime startedAt,
			LocalDateTime endedAt, String failureReason, Long computeTargetId, String pipelineName) {
	}

	public record StepView(String stepName, Integer attemptNo, StepState state, Boolean cacheHit, String outputUri,
			LocalDateTime startedAt, LocalDateTime endedAt) {
	}

	public record RegistrationView(RegistrationState state, Long modelId, String failureReason) {
	}

	/** One attempt of a run, for the run detail dialog. */
	public record AttemptView(Integer attempt, String state, LocalDateTime startedAt, LocalDateTime finishedAt, String message) {
	}

	/**
	 * Run detail. Carries every RunSummary field, plus the target, params, attempts and monitoring projection.
	 * connectionId / connectionName are the connection the run was submitted with (null for older runs).
	 */
	public record RunDetail(String runId, String displayName, Long projectId, Long templateId, String templateName,
			Integer templateVersion, String datasetId, String datasetVersion, Map<String, Object> resources, String state,
			Integer queuePosition, LocalDateTime createdAt, Long computeTargetId, String computeTargetName, Short priority,
			Map<String, Object> params, List<AttemptView> attempts, String message, Integer currentAttempt,
			LocalDateTime startedAt, LocalDateTime finishedAt, String failureReason, List<StepView> steps, Object evaluation,
			RegistrationView registration, List<String> allowedActions, Long version, Integer connectionId,
			String connectionName, PipelineExecution pipeline) {
	}

	public record ResumeRequest(Long checkpointId) {
	}

	/** Optional free-text reason, kept in the APPROVED event for audit. */
	public record ApproveRequest(String reason) {
	}

	public record ActionResponse(String operationId, String deploymentId, RunState state, Integer attempt, Long version,
			RegistrationView registration) {
	}

	public record LogsResponse(String runId, Integer attempt, String logs) {
	}

	// ---- monitoring ------------------------------------------------------
	public record EventView(Long sequence, String type, String state, JsonNode payload, LocalDateTime ts) {
	}

	public record EventsResponse(List<EventView> events, Long latestSequence) {
	}

	public record MetricPoint(Long step, Double value, LocalDateTime timestamp) {
	}

	public record MetricSeries(String name, String unit, List<MetricPoint> points) {
	}

	public record CheckpointView(Long checkpointId, Long step, LocalDateTime createdAt, Boolean valid, Boolean best, String uri) {
	}

	public record CheckpointsResponse(List<CheckpointView> checkpoints) {
	}

	/** WebSocket payload on /topic/training/deployments/{deploymentId}. */
	public record RealtimeMessage(String deploymentId, String type, String state, Long version, String timestamp) {
	}

	// ---- admin -----------------------------------------------------------
	public record QuotaRequest(Long projectId, Long computeTargetId, Integer maxConcurrentGpus, Short priorityCeiling,
			Integer gpuHoursMonth) {
	}

	public record QuotaView(Long id, Long projectId, Long computeTargetId, Integer maxConcurrentGpus, Short priorityCeiling,
			Integer gpuHoursMonth) {
	}

	/** {@code connectionId}: link a connection (mldatasource.id) to the target; 0 removes the link, null leaves it unchanged. */
	public record TargetRequest(String name, TargetType type, String executorUrl, Map<String, Object> config,
			String credentialRef, Boolean enabled, Integer connectionId) {
	}

	/** Admin view of a target. Includes the executor URL, so it is served only on the admin path. */
	public record TargetView(Long id, String name, TargetType type, String executorUrl, TargetStatus status,
			LocalDateTime lastCheckedAt, Boolean enabled, Long rowVersion, Integer connectionId) {
	}

	/**
	 * One row of GET /queue. {@code projectId} is set only for the caller's own runs; other projects' rows carry null,
	 * so the queue shows ordering and load without revealing which project a run belongs to.
	 * {@code queuePosition} is set only for QUEUED rows. {@code computeTargetId} is the runtime the run is on.
	 */
	public record QueueEntry(String runId, Long projectId, String state, Integer gpus, Short priority, Integer queuePosition,
			Long computeTargetId) {
	}

	/**
	 * Live connectivity of a target, for the user-facing health check. {@code reason} is set only when {@code ok} is false.
	 * {@code checkedAt} is when the probe ran (not stored).
	 */
	public record TargetHealthView(Long targetId, Boolean ok, LocalDateTime checkedAt, String reason) {
	}

	// ---- user-facing views (any user with training:run; no executor URL, no credentials) ----
	/** A compute target as the UI reads it: {@code config.gpuTypes} only. executorUrl and credentialRef are never included. */
	public record ComputeTargetOption(Long id, String name, TargetType type, TargetStatus status, Boolean enabled,
			Map<String, List<String>> config, Integer connectionId) {
	}

	/**
	 * A connection the wizard can pick. Picking it selects {@code computeTargetId}; null means it is not linked to a
	 * target yet. Connection details (URLs, tokens) are never included.
	 */
	public record ConnectionOption(Integer id, String name, String alias, String type, Long computeTargetId,
			String computeTargetName) {
	}

	/** A dataset the wizard can pick: id (the name a run stores), display name, and the version the run pins. */
	public record DatasetOption(String id, String name, String version) {
	}

	/**
	 * A project's GPU usage on all its targets. estimatedWaitMinutes is null until the queue projection exists.
	 * The design has no CPU or memory quota, so those fields are not part of this view.
	 */
	public record QuotaCapacityView(Long projectId, Integer quotaGpus, Integer usedGpus, Short priorityCeiling,
			Integer queuedRuns, Integer estimatedWaitMinutes, Integer freeGpus) {
	}

	// ---- internal event envelope (SDK / pod -> ICIP) ---------------------
	public record EventEnvelope(String type, String runId, Integer attempt, String ts, String idempotencyKey, JsonNode payload) {
	}

	public record EventAck(boolean accepted, boolean duplicate, boolean applied, Long sequence) {
	}
}

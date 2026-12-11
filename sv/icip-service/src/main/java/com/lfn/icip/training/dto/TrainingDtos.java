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
			Map<String, Object> evalGates, Map<String, Object> retryPolicy) {
	}

	public record TemplateView(Long id, String name, Integer version, Framework framework, String image, String entrypoint,
			Long projectId, String createdBy, LocalDateTime createdAt, Boolean active, JsonNode paramSchema,
			JsonNode defaultResources, JsonNode evalGates, JsonNode retryPolicy) {
	}

	// ---- runs ------------------------------------------------------------
	public record SubmitRunRequest(Long projectId, Long templateId, Long computeTargetId, String datasetId,
			String datasetVersion, Map<String, Object> params, Map<String, Object> resources, Integer priority,
			String displayName, DatasetRef dataset, Integer templateVersion) {
	}

	/** Nested form sent by the MTaaS front end: {"dataset": {"id": ..., "version": ...}}. Flat datasetId/datasetVersion win when both are sent. */
	public record DatasetRef(String id, String version) {
	}

	@JsonInclude(JsonInclude.Include.NON_NULL)
	public record SubmitRunResponse(String runId, RunState state, Integer queuePosition, Integer priority) {
	}

	public record RunSummary(String runId, Long projectId, RunState state, Short priority, Integer currentAttempt,
			LocalDateTime queuedAt, LocalDateTime startedAt, LocalDateTime endedAt, String failureReason, String displayName) {
	}

	public record StepView(String stepName, Integer attemptNo, StepState state, Boolean cacheHit, String outputUri,
			LocalDateTime startedAt, LocalDateTime endedAt) {
	}

	public record RegistrationView(RegistrationState state, Long modelId, String failureReason) {
	}

	public record RunDetail(String runId, Long projectId, RunState state, String message, Integer currentAttempt,
			LocalDateTime startedAt, LocalDateTime finishedAt, String failureReason, List<StepView> steps,
			Object evaluation, RegistrationView registration, List<String> allowedActions, Long version, String displayName) {
	}

	public record ResumeRequest(Long checkpointId) {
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
	public record RealtimeMessage(String deploymentId, String type, RunState state, Long version, LocalDateTime timestamp) {
	}

	// ---- admin -----------------------------------------------------------
	public record QuotaRequest(Long projectId, Long computeTargetId, Integer maxConcurrentGpus, Short priorityCeiling,
			Integer gpuHoursMonth) {
	}

	public record QuotaView(Long id, Long projectId, Long computeTargetId, Integer maxConcurrentGpus, Short priorityCeiling,
			Integer gpuHoursMonth) {
	}

	public record TargetRequest(String name, TargetType type, String executorUrl, Map<String, Object> config,
			String credentialRef, Boolean enabled) {
	}

	public record TargetView(Long id, String name, TargetType type, String executorUrl, TargetStatus status,
			LocalDateTime lastCheckedAt, Boolean enabled, Long rowVersion) {
	}

	public record QueueEntry(String runId, Long projectId, Short priority, LocalDateTime queuedAt, Integer position) {
	}

	// ---- user-facing views (any user with training:run; no executor URL, no credentials) ----
	/** A compute target as the wizard needs it. executorUrl and credentialRef are never included. */
	public record ComputeTargetOption(Long id, String name, Boolean available, List<String> gpuTypes) {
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

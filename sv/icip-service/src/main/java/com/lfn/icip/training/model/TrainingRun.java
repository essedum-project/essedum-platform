package com.lfn.icip.training.model;

import java.time.LocalDateTime;

import org.hibernate.annotations.JdbcTypeCode;
import org.hibernate.type.SqlTypes;

import com.lfn.icip.training.model.enums.*;
import com.lfn.icip.training.util.TrainingUtil;

import jakarta.persistence.*;
import lombok.Getter;
import lombok.NoArgsConstructor;
import lombok.Setter;

/** One requested training. Aggregate root; optimistic locking via row_version. */
@Getter @Setter @NoArgsConstructor @Entity @Table(name = "training_run")
public class TrainingRun {
	@Id @GeneratedValue(strategy = GenerationType.IDENTITY) private Long id;
	@Column(name = "run_uuid", nullable = false, length = 36, unique = true) private String runUuid;
	@Column(name = "project_id", nullable = false) private Long projectId;
	@Column(name = "template_id", nullable = false) private Long templateId;
	@Column(name = "template_version", nullable = false) private Integer templateVersion;
	@Column(name = "compute_target_id", nullable = false) private Long computeTargetId;
	/** Connection the run was submitted with; it selected computeTargetId. Null for runs submitted by target only. */
	@Column(name = "connection_id") private Integer connectionId;
	@Column(name = "dataset_id", nullable = false, length = 128) private String datasetId;
	@Column(name = "dataset_version", nullable = false, length = 64) private String datasetVersion;
	/** Organization the dataset belongs to (ICIP datasets are keyed by name + organization). */
	@Column(name = "organization", length = 128) private String organization;
	@Column(name = "display_name", length = 128) private String displayName;
	/** Agent pipeline the run was started for; lets the pipeline's Monitor tab find its run. Null when not from a pipeline. */
	@Column(name = "pipeline_name", length = 128) private String pipelineName;
	@JdbcTypeCode(SqlTypes.JSON) @Column(name = "pipeline_snapshot") private String pipelineSnapshot;
	@JdbcTypeCode(SqlTypes.JSON) @Column(nullable = false) private String params;
	@JdbcTypeCode(SqlTypes.JSON) @Column(nullable = false) private String resources;
	@Column(nullable = false) private Short priority = 50;
	@Enumerated(EnumType.STRING) @Column(nullable = false, length = 24) private RunState state;
	@Column(name = "current_attempt", nullable = false) private Integer currentAttempt = 0;
	@Column(name = "resume_checkpoint_id") private Long resumeCheckpointId;
	@Column(name = "failure_reason", length = 1024) private String failureReason;
	@Column(name = "callback_token_hash", length = 64) private String callbackTokenHash;
	@Enumerated(EnumType.STRING) @Column(name = "registration_state", nullable = false, length = 24) private RegistrationState registrationState = RegistrationState.NOT_APPLICABLE;
	@Column(name = "registered_model_id") private Long registeredModelId;
	@Column(name = "registration_failure", length = 1024) private String registrationFailure;
	@Column(name = "queued_at", nullable = false) private LocalDateTime queuedAt;
	@Column(name = "admitted_at") private LocalDateTime admittedAt;
	@Column(name = "started_at") private LocalDateTime startedAt;
	@Column(name = "ended_at") private LocalDateTime endedAt;
	@Column(name = "created_by", nullable = false, length = 128) private String createdBy;
	@Version @Column(name = "row_version", nullable = false) private Long rowVersion;

	@PrePersist void onCreate() { if (queuedAt == null) queuedAt = TrainingUtil.now(); if (rowVersion == null) rowVersion = 0L; if (currentAttempt == null) currentAttempt = 0; if (registrationState == null) registrationState = RegistrationState.NOT_APPLICABLE; }
}

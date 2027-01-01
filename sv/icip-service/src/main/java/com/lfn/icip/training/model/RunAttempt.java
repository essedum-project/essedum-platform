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

/** One execution try of a run (one RUNNING period). */
@Getter @Setter @NoArgsConstructor @Entity @Table(name = "run_attempt",
		uniqueConstraints = @UniqueConstraint(name = "uk_attempt_run_no", columnNames = { "run_id", "attempt_no" }))
public class RunAttempt {
	@Id @GeneratedValue(strategy = GenerationType.IDENTITY) private Long id;
	@Column(name = "run_id", nullable = false) private Long runId;
	@Column(name = "attempt_no", nullable = false) private Integer attemptNo;
	@Column(name = "executor_task_id", length = 128) private String executorTaskId;
	@Enumerated(EnumType.STRING) @Column(nullable = false, length = 24) private TaskState state = TaskState.PENDING;
	@Column(name = "exit_reason", length = 64) private String exitReason;
	@Column(name = "failure_reason", length = 1024) private String failureReason;
	@Column(name = "started_at") private LocalDateTime startedAt;
	@Column(name = "ended_at") private LocalDateTime endedAt;
	@Column(name = "created_at", nullable = false) private LocalDateTime createdAt;

	@PrePersist void onCreate() { createdAt = TrainingUtil.now(); if (state == null) state = TaskState.PENDING; }
}

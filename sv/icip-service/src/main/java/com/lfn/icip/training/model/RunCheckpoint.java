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

/** Saved training state. */
@Getter @Setter @NoArgsConstructor @Entity @Table(name = "run_checkpoint")
public class RunCheckpoint {
	@Id @GeneratedValue(strategy = GenerationType.IDENTITY) private Long id;
	@Column(name = "run_id", nullable = false) private Long runId;
	@Column(name = "global_step", nullable = false) private Long globalStep;
	@Column private Integer epoch;
	@Column(nullable = false, length = 1024) private String uri;
	@Column(name = "manifest_sha256", nullable = false, length = 64) private String manifestSha256;
	@Column(name = "size_bytes") private Long sizeBytes;
	@JdbcTypeCode(SqlTypes.JSON) private String metrics;
	@Column(name = "is_best", nullable = false) private Boolean best = false;
	@Column(name = "deleted_at") private LocalDateTime deletedAt;
	@Column(name = "created_at", nullable = false) private LocalDateTime createdAt;

	@PrePersist void onCreate() { createdAt = TrainingUtil.now(); if (best == null) best = false; }
}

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

/** Bounded GPU share per project and compute target. */
@Getter @Setter @NoArgsConstructor @Entity @Table(name = "gpu_quota",
		uniqueConstraints = @UniqueConstraint(name = "uk_quota_project_target", columnNames = { "project_id", "compute_target_id" }))
public class GpuQuota {
	@Id @GeneratedValue(strategy = GenerationType.IDENTITY) private Long id;
	@Column(name = "project_id", nullable = false) private Long projectId;
	@Column(name = "compute_target_id", nullable = false) private Long computeTargetId;
	@Column(name = "max_concurrent_gpus", nullable = false) private Integer maxConcurrentGpus;
	@Column(name = "priority_ceiling", nullable = false) private Short priorityCeiling = 50;
	@Column(name = "gpu_hours_month") private Integer gpuHoursMonth;
	@Column(name = "created_at", nullable = false) private LocalDateTime createdAt;
	@Column(name = "updated_at", nullable = false) private LocalDateTime updatedAt;

	@PrePersist void onCreate() { createdAt = TrainingUtil.now(); updatedAt = createdAt; if (priorityCeiling == null) priorityCeiling = 50; }
	@PreUpdate void onUpdate() { updatedAt = TrainingUtil.now(); }
}

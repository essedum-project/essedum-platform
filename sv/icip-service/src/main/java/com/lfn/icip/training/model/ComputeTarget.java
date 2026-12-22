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

/** Reachable training target. Optimistic locking via row_version. */
@Getter @Setter @NoArgsConstructor @Entity @Table(name = "compute_target")
public class ComputeTarget {
	@Id @GeneratedValue(strategy = GenerationType.IDENTITY) private Long id;
	@Column(nullable = false, length = 128) private String name;
	@Enumerated(EnumType.STRING) @Column(nullable = false, length = 24) private TargetType type;
	@Column(name = "executor_url", nullable = false, length = 512) private String executorUrl;
	@JdbcTypeCode(SqlTypes.JSON) private String config;
	@Column(name = "credential_ref", length = 255) private String credentialRef;
	/** Connection (mldatasource.id) that selects this target in the run wizard. */
	@Column(name = "connection_id", unique = true) private Integer connectionId;
	@Enumerated(EnumType.STRING) @Column(nullable = false, length = 16) private TargetStatus status = TargetStatus.UNREACHABLE;
	@Column(name = "last_checked_at") private LocalDateTime lastCheckedAt;
	@Column(nullable = false) private Boolean enabled = true;
	@Version @Column(name = "row_version", nullable = false) private Long rowVersion;
	@Column(name = "created_at", nullable = false) private LocalDateTime createdAt;
	@Column(name = "updated_at", nullable = false) private LocalDateTime updatedAt;

	@PrePersist void onCreate() { createdAt = TrainingUtil.now(); updatedAt = createdAt; if (rowVersion == null) rowVersion = 0L; }
	@PreUpdate void onUpdate() { updatedAt = TrainingUtil.now(); }
}

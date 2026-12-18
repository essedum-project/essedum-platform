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

/** Reusable step output keyed by SHA-256. */
@Getter @Setter @NoArgsConstructor @Entity @Table(name = "step_cache")
public class StepCache {
	@Id @Column(name = "cache_key", length = 64) private String cacheKey;
	@Column(name = "project_id", nullable = false) private Long projectId;
	@Column(name = "output_uri", nullable = false, length = 1024) private String outputUri;
	@Column(name = "producer_run_id") private Long producerRunId;
	@Column(name = "size_bytes") private Long sizeBytes;
	@Column(name = "last_hit_at") private LocalDateTime lastHitAt;
	@Column(name = "created_at", nullable = false) private LocalDateTime createdAt;

	@PrePersist void onCreate() { createdAt = TrainingUtil.now(); }
}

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

/** Per-step state inside a workflow of one attempt. */
@Getter @Setter @NoArgsConstructor @Entity @Table(name = "run_step")
public class RunStep {
	@Id @GeneratedValue(strategy = GenerationType.IDENTITY) private Long id;
	@Column(name = "run_id", nullable = false) private Long runId;
	@Column(name = "attempt_no", nullable = false) private Integer attemptNo;
	@Column(name = "step_name", nullable = false, length = 128) private String stepName;
	@Enumerated(EnumType.STRING) @Column(nullable = false, length = 16) private StepState state = StepState.PENDING;
	@Column(name = "cache_key", length = 64) private String cacheKey;
	@Column(name = "cache_hit", nullable = false) private Boolean cacheHit = false;
	@Column(name = "output_uri", length = 1024) private String outputUri;
	@Column(name = "started_at") private LocalDateTime startedAt;
	@Column(name = "ended_at") private LocalDateTime endedAt;

	@PrePersist void onCreate() { if (state == null) state = StepState.PENDING; if (cacheHit == null) cacheHit = false; }
}

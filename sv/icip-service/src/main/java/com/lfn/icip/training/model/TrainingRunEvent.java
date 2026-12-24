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

/** Append-only event log, monotonic sequence per run. idempotency_key dedupes SDK replays. */
@Getter @Setter @NoArgsConstructor @Entity @Table(name = "training_run_event")
public class TrainingRunEvent {
	@Id @GeneratedValue(strategy = GenerationType.IDENTITY) private Long id;
	@Column(name = "run_id", nullable = false) private Long runId;
	@Column(nullable = false) private Long sequence;
	@Column(nullable = false, length = 32) private String type;
	@Column(length = 24) private String state;
	@JdbcTypeCode(SqlTypes.JSON) private String payload;
	@Column(name = "idempotency_key", nullable = false, length = 160, unique = true) private String idempotencyKey;
	@Column(nullable = false) private LocalDateTime ts;
}

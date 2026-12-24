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

/** Stored response for an Idempotency-Key on stop / resume / registration retry. */
@Getter @Setter @NoArgsConstructor @Entity @Table(name = "training_idempotency")
public class IdempotencyRecord {
	@Id @Column(name = "idempotency_key", length = 128) private String idempotencyKey;
	@Column(name = "run_id") private Long runId;
	@Column(nullable = false, length = 32) private String operation;
	/** SHA-256 of the canonical request (caller + body). A reused key with a different hash is a 409. Null on legacy rows. */
	@Column(name = "request_hash", length = 64) private String requestHash;
	@JdbcTypeCode(SqlTypes.JSON) @Column(name = "response_json", nullable = false) private String responseJson;
	@Column(name = "created_at", nullable = false) private LocalDateTime createdAt;

	@PrePersist void onCreate() { createdAt = TrainingUtil.now(); }
}

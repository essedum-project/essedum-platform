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

/** Lineage graph node. Unique (kind, ref) enforced by a raw prefix index in the Liquibase changelog. */
@Getter @Setter @NoArgsConstructor @Entity @Table(name = "lineage_node")
public class LineageNode {
	@Id @GeneratedValue(strategy = GenerationType.IDENTITY) private Long id;
	@Enumerated(EnumType.STRING) @Column(nullable = false, length = 24) private LineageKind kind;
	@Column(nullable = false, length = 512) private String ref;
	@JdbcTypeCode(SqlTypes.JSON) private String attributes;
	@Column(name = "created_at", nullable = false) private LocalDateTime createdAt;

	@PrePersist void onCreate() { createdAt = TrainingUtil.now(); }
}

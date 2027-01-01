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

/** Lineage graph edge (from -> to). */
@Getter @Setter @NoArgsConstructor @Entity @Table(name = "lineage_edge")
public class LineageEdge {
	@Id @GeneratedValue(strategy = GenerationType.IDENTITY) private Long id;
	@Column(name = "from_node_id", nullable = false) private Long fromNodeId;
	@Column(name = "to_node_id", nullable = false) private Long toNodeId;
	@Enumerated(EnumType.STRING) @Column(nullable = false, length = 24) private LineageRelation relation;
	@Column(name = "created_at", nullable = false) private LocalDateTime createdAt;

	@PrePersist void onCreate() { createdAt = TrainingUtil.now(); }
}

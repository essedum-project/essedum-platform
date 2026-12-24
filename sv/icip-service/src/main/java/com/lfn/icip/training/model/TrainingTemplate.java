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

/** Reusable recipe. PUT creates a new version row; a published version is never mutated. */
@Getter @Setter @NoArgsConstructor @Entity @Table(name = "training_template")
public class TrainingTemplate {
	@Id @GeneratedValue(strategy = GenerationType.IDENTITY) private Long id;
	@Column(nullable = false, length = 128) private String name;
	@Column(nullable = false) private Integer version;
	@Enumerated(EnumType.STRING) @Column(nullable = false, length = 24) private Framework framework;
	@Column(nullable = false, length = 512) private String image;
	@Column(length = 512) private String entrypoint;
	@JdbcTypeCode(SqlTypes.JSON) @Column(name = "param_schema", nullable = false) private String paramSchema;
	@JdbcTypeCode(SqlTypes.JSON) @Column(name = "workflow_def", nullable = false) private String workflowDef;
	@JdbcTypeCode(SqlTypes.JSON) @Column(name = "default_resources") private String defaultResources;
	@JdbcTypeCode(SqlTypes.JSON) @Column(name = "eval_gates") private String evalGates;
	@JdbcTypeCode(SqlTypes.JSON) @Column(name = "retry_policy") private String retryPolicy;
	@Column(name = "project_id", nullable = false) private Long projectId;
	@Column(name = "created_by", nullable = false, length = 128) private String createdBy;
	@Column(name = "created_at", nullable = false) private LocalDateTime createdAt;
	@Column(name = "updated_at", nullable = false) private LocalDateTime updatedAt;
	@Column(nullable = false) private Boolean active = true;
	@Column(name = "description", length = 1024) private String description;
	@JdbcTypeCode(SqlTypes.JSON) @Column(name = "tags") private String tags;

	@PrePersist void onCreate() { createdAt = TrainingUtil.now(); updatedAt = createdAt; if (active == null) active = true; }
	@PreUpdate void onUpdate() { updatedAt = TrainingUtil.now(); }
}

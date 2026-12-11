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

/** Metric time series point. Inserted in JDBC batches of 500. */
@Getter @Setter @NoArgsConstructor @Entity @Table(name = "run_metric")
public class RunMetric {
	@Id @GeneratedValue(strategy = GenerationType.IDENTITY) private Long id;
	@Column(name = "run_id", nullable = false) private Long runId;
	@Column(nullable = false, length = 64) private String name;
	@Column(name = "global_step", nullable = false) private Long globalStep;
	@Column(nullable = false) private Double value;
	@Column(nullable = false) private LocalDateTime ts;
}

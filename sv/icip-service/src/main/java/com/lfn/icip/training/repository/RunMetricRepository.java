package com.lfn.icip.training.repository;

import java.time.LocalDateTime;
import java.util.*;

import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.*;
import org.springframework.data.repository.query.Param;
import jakarta.persistence.LockModeType;

import com.lfn.icip.training.model.*;
import com.lfn.icip.training.model.enums.*;

public interface RunMetricRepository extends JpaRepository<RunMetric, Long> {
	List<RunMetric> findByRunIdAndNameAndGlobalStepGreaterThanEqualOrderByGlobalStepAsc(Long runId, String name, Long fromStep);
	@Query("select distinct m.name from RunMetric m where m.runId = :runId order by m.name")
	List<String> findDistinctNames(@Param("runId") Long runId);
}

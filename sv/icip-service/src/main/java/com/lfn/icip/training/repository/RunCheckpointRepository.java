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

public interface RunCheckpointRepository extends JpaRepository<RunCheckpoint, Long> {
	List<RunCheckpoint> findByRunIdOrderByGlobalStepDesc(Long runId);
	Optional<RunCheckpoint> findByIdAndRunId(Long id, Long runId);
	Optional<RunCheckpoint> findTopByRunIdAndDeletedAtIsNullOrderByGlobalStepDesc(Long runId);
}

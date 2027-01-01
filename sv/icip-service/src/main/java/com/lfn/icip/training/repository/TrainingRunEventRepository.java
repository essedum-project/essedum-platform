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

public interface TrainingRunEventRepository extends JpaRepository<TrainingRunEvent, Long> {
	Optional<TrainingRunEvent> findTopByRunIdOrderBySequenceDesc(Long runId);
	Optional<TrainingRunEvent> findTopByRunIdAndTypeOrderBySequenceDesc(Long runId, String type);
	List<TrainingRunEvent> findByRunIdAndSequenceGreaterThanOrderBySequenceAsc(Long runId, Long afterSequence, Pageable pageable);
	boolean existsByIdempotencyKey(String idempotencyKey);
}

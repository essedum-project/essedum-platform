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

public interface TrainingTemplateRepository extends JpaRepository<TrainingTemplate, Long> {
	Page<TrainingTemplate> findByProjectIdOrderByNameAscVersionDesc(Long projectId, Pageable pageable);
	Optional<TrainingTemplate> findTopByNameOrderByVersionDesc(String name);

	Optional<TrainingTemplate> findTopByProjectIdAndNameOrderByVersionDesc(Long projectId, String name);
	Optional<TrainingTemplate> findByIdAndProjectId(Long id, Long projectId);
}

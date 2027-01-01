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

public interface TrainingRunRepository extends JpaRepository<TrainingRun, Long> {
	Optional<TrainingRun> findByRunUuid(String runUuid);

	/** Row lock used to serialise event ingestion and state changes for one run. */
	@Lock(LockModeType.PESSIMISTIC_WRITE)
	@Query("select r from TrainingRun r where r.runUuid = :runUuid")
	Optional<TrainingRun> lockByRunUuid(@Param("runUuid") String runUuid);

	Page<TrainingRun> findByProjectIdOrderByQueuedAtDesc(Long projectId, Pageable pageable);
	Page<TrainingRun> findByProjectIdAndStateOrderByQueuedAtDesc(Long projectId, RunState state, Pageable pageable);
	Page<TrainingRun> findByProjectIdAndPipelineNameOrderByQueuedAtDesc(Long projectId, String pipelineName, Pageable pageable);
	Page<TrainingRun> findByProjectIdAndTemplateIdOrderByQueuedAtDesc(Long projectId, Long templateId, Pageable pageable);
	Page<TrainingRun> findByProjectIdAndTemplateIdAndStateOrderByQueuedAtDesc(Long projectId, Long templateId, RunState state,
			Pageable pageable);

	/** Runs of one project on one target, newest first. A null state or templateId leaves that filter off. */
	@Query(value = "select r from TrainingRun r where r.projectId = :projectId and r.computeTargetId = :targetId"
			+ " and (:state is null or r.state = :state) and (:templateId is null or r.templateId = :templateId)"
			+ " order by r.queuedAt desc",
			countQuery = "select count(r) from TrainingRun r where r.projectId = :projectId and r.computeTargetId = :targetId"
			+ " and (:state is null or r.state = :state) and (:templateId is null or r.templateId = :templateId)")
	Page<TrainingRun> findByProjectIdAndComputeTargetIdFiltered(@Param("projectId") Long projectId, @Param("targetId") Long targetId,
			@Param("state") RunState state, @Param("templateId") Long templateId, Pageable pageable);
	List<TrainingRun> findByComputeTargetIdAndStateOrderByPriorityDescQueuedAtAsc(Long computeTargetId, RunState state);
	List<TrainingRun> findByComputeTargetIdAndStateIn(Long computeTargetId, Collection<RunState> states);
	List<TrainingRun> findByStateIn(Collection<RunState> states);
	List<TrainingRun> findByProjectIdAndStateIn(Long projectId, Collection<RunState> states);
	List<TrainingRun> findByStateAndQueuedAtBefore(RunState state, LocalDateTime before);
}

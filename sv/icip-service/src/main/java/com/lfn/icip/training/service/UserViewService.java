package com.lfn.icip.training.service;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import org.springframework.data.domain.Sort;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.lfn.icip.dataset.model.ICIPDataset;
import com.lfn.icip.dataset.service.impl.ICIPDatasetService;
import com.lfn.icip.training.admission.CapacityCache;
import com.lfn.icip.training.dto.TrainingDtos.ComputeTargetOption;
import com.lfn.icip.training.dto.TrainingDtos.DatasetOption;
import com.lfn.icip.training.dto.TrainingDtos.QuotaCapacityView;
import com.lfn.icip.training.dto.TrainingDtos.QuotaView;
import com.lfn.icip.training.exception.TrainingException.ResourceNotFoundException;
import com.lfn.icip.training.executor.ExecutorDtos.ClusterInfo;
import com.lfn.icip.training.model.ComputeTarget;
import com.lfn.icip.training.model.TrainingRun;
import com.lfn.icip.training.model.enums.RunState;
import com.lfn.icip.training.model.enums.TargetStatus;
import com.lfn.icip.training.repository.ComputeTargetRepository;
import com.lfn.icip.training.repository.TrainingRunRepository;

import lombok.RequiredArgsConstructor;

/**
 * Read-only views for the run wizard and the capacity card. These are for normal users (training:run), so they
 * expose no executor URL, no credential reference, and no other project's data.
 */
@Service
@RequiredArgsConstructor
public class UserViewService {

	private final ComputeTargetRepository targetRepository;
	private final TrainingRunRepository runRepository;
	private final QuotaService quotaService;
	private final CapacityCache capacityCache;
	private final ICIPDatasetService datasetService;
	private final ObjectMapper mapper;

	// ---- datasets -----------------------------------------------------------

	/**
	 * Datasets of an organization, for the wizard's dropdowns. id is the dataset name (what a run stores as datasetId).
	 * version is provisional: the dataset model has no version column, so it is a fingerprint of the dataset's schema
	 * and attributes. It changes when the dataset's definition changes. See the decision note in the submit path.
	 */
	@Transactional(readOnly = true)
	public List<DatasetOption> datasets(String org) {
		if (org == null || org.isBlank()) {
			throw new IllegalArgumentException("org is required");
		}
		return datasetService.getDatasetsByOrg(org).stream().map(UserViewService::datasetOption).toList();
	}

	static DatasetOption datasetOption(ICIPDataset d) {
		return new DatasetOption(d.getName(), d.getName(), fingerprint(d));
	}

	/** First 12 hex characters of SHA-256 over the dataset's id, schema and attributes. */
	static String fingerprint(ICIPDataset d) {
		String source = d.getId() + "|" + nullToEmpty(d.getSchemajson()) + "|" + nullToEmpty(d.getAttributes());
		try {
			byte[] digest = MessageDigest.getInstance("SHA-256").digest(source.getBytes(StandardCharsets.UTF_8));
			return HexFormat.of().formatHex(digest).substring(0, 12);
		} catch (java.security.NoSuchAlgorithmException e) {
			throw new IllegalStateException("SHA-256 not available", e);
		}
	}

	private static String nullToEmpty(String s) {
		return s == null ? "" : s;
	}

	// ---- compute targets ----------------------------------------------------

	/** All targets, disabled ones included (the UI greys them out). No executor URL, no credential reference. */
	@Transactional(readOnly = true)
	public List<ComputeTargetOption> computeTargets() {
		return targetRepository.findAll(Sort.by("id")).stream().map(this::option).toList();
	}

	/** Live cluster view of one target (server version, node pools, nodes, GPU types), read through the executor. */
	@Transactional(readOnly = true)
	public ClusterInfo clusterInfo(Long targetId) {
		ComputeTarget target = targetRepository.findById(targetId)
				.orElseThrow(() -> new ResourceNotFoundException("Compute target not found"));
		return capacityCache.clusterInfo(target);
	}

	private ComputeTargetOption option(ComputeTarget t) {
		return new ComputeTargetOption(t.getId(), t.getName(), t.getType(), t.getStatus(), t.getEnabled(),
				Map.of("gpuTypes", gpuTypesOf(t)));
	}

	/** GPU types pinned in the target config win; otherwise the ones the cluster reports live (empty if unreachable). */
	private List<String> gpuTypesOf(ComputeTarget t) {
		List<String> configured = gpuTypes(t.getConfig());
		if (!configured.isEmpty() || !Boolean.TRUE.equals(t.getEnabled()) || t.getStatus() == TargetStatus.UNREACHABLE) {
			return configured;
		}
		try {
			List<String> live = capacityCache.clusterInfo(t).gpuTypes();
			return live == null ? List.of() : live;
		} catch (RuntimeException e) {
			return List.of();
		}
	}

	/** Target config may list the GPU types it offers: {"gpuTypes": ["A100", "T4"], ...}. Absent means none listed. */
	List<String> gpuTypes(String config) {
		if (config == null || config.isBlank()) {
			return List.of();
		}
		try {
			JsonNode types = mapper.readTree(config).path("gpuTypes");
			if (!types.isArray()) {
				return List.of();
			}
			return mapper.convertValue(types, mapper.getTypeFactory().constructCollectionType(List.class, String.class));
		} catch (Exception e) {
			return List.of();
		}
	}

	// ---- quota and capacity -------------------------------------------------

	/**
	 * Quota and usage for one project, summed over its targets.
	 * freeGpus = for each target, min(quota left for the project there, GPUs the executor reports free), summed.
	 * An executor that cannot be reached counts as zero free GPUs, so the card never promises capacity it cannot see.
	 */
	@Transactional(readOnly = true)
	public QuotaCapacityView quotaCapacity(Long projectId) {
		List<QuotaView> quotas = quotaService.list(projectId);
		int quotaGpus = quotas.stream().mapToInt(q -> q.maxConcurrentGpus() == null ? 0 : q.maxConcurrentGpus()).sum();
		short ceiling = (short) quotas.stream().mapToInt(q -> q.priorityCeiling() == null ? 0 : q.priorityCeiling()).max().orElse(0);

		Map<Long, Integer> usedByTarget = new HashMap<>();
		int usedGpus = 0;
		int queuedRuns = 0;
		for (TrainingRun run : runRepository.findByProjectIdAndStateIn(projectId,
				List.of(RunState.QUEUED, RunState.ADMITTED, RunState.RUNNING, RunState.EVALUATING))) {
			if (run.getState() == RunState.QUEUED) {
				queuedRuns++;
			} else {
				int gpus = gpusOf(run.getResources());
				usedGpus += gpus;
				usedByTarget.merge(run.getComputeTargetId(), gpus, Integer::sum);
			}
		}

		int freeGpus = 0;
		for (QuotaView q : quotas) {
			int max = q.maxConcurrentGpus() == null ? 0 : q.maxConcurrentGpus();
			int quotaLeft = Math.max(max - usedByTarget.getOrDefault(q.computeTargetId(), 0), 0);
			freeGpus += Math.min(quotaLeft, executorFreeGpus(q.computeTargetId()));
		}
		return new QuotaCapacityView(projectId, quotaGpus, usedGpus, ceiling, queuedRuns, null, freeGpus);
	}

	private int executorFreeGpus(Long computeTargetId) {
		ComputeTarget target = targetRepository.findById(computeTargetId).orElse(null);
		if (target == null || !Boolean.TRUE.equals(target.getEnabled()) || target.getStatus() == TargetStatus.UNREACHABLE) {
			return 0;
		}
		try {
			Integer free = capacityCache.get(target).freeGpus();
			return free == null ? 0 : Math.max(free, 0);
		} catch (RuntimeException e) {
			return 0;
		}
	}

	int gpusOf(String resourcesJson) {
		try {
			Map<String, Object> resources = mapper.readValue(resourcesJson, mapper.getTypeFactory()
					.constructMapType(Map.class, String.class, Object.class));
			Object gpus = resources.get("gpus");
			return gpus instanceof Number n ? n.intValue() : 0;
		} catch (Exception e) {
			return 0;
		}
	}
}

package com.lfn.icip.training.service;

import java.util.List;
import java.util.Optional;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.lfn.icip.training.dto.TrainingDtos.QuotaRequest;
import com.lfn.icip.training.dto.TrainingDtos.QuotaView;
import com.lfn.icip.training.exception.TrainingException.ResourceNotFoundException;
import com.lfn.icip.training.exception.TrainingException.ValidationException;
import com.lfn.icip.training.model.GpuQuota;
import com.lfn.icip.training.repository.ComputeTargetRepository;
import com.lfn.icip.training.repository.GpuQuotaRepository;

import lombok.RequiredArgsConstructor;

/** Per project + target GPU quota (MTaaS 4.6). */
@Service
@RequiredArgsConstructor
public class QuotaService {

	private final GpuQuotaRepository quotaRepository;
	private final ComputeTargetRepository targetRepository;

	public Optional<GpuQuota> find(Long projectId, Long computeTargetId) {
		return quotaRepository.findByProjectIdAndComputeTargetId(projectId, computeTargetId);
	}

	@Transactional(readOnly = true)
	public List<QuotaView> list(Long projectId) {
		return quotaRepository.findByProjectId(projectId).stream().map(QuotaService::view).toList();
	}

	@Transactional
	public QuotaView upsert(QuotaRequest req) {
		if (req.projectId() == null || req.computeTargetId() == null) {
			throw new ValidationException("projectId and computeTargetId are required");
		}
		if (!targetRepository.existsById(req.computeTargetId())) {
			throw new ResourceNotFoundException("Compute target not found");
		}
		if (req.maxConcurrentGpus() == null || req.maxConcurrentGpus() < 0) {
			throw new ValidationException("maxConcurrentGpus must be >= 0");
		}
		short ceiling = req.priorityCeiling() == null ? 50 : req.priorityCeiling();
		if (ceiling < 0 || ceiling > 100) {
			throw new ValidationException("priorityCeiling must be between 0 and 100");
		}
		GpuQuota quota = quotaRepository.findByProjectIdAndComputeTargetId(req.projectId(), req.computeTargetId())
				.orElseGet(GpuQuota::new);
		quota.setProjectId(req.projectId());
		quota.setComputeTargetId(req.computeTargetId());
		quota.setMaxConcurrentGpus(req.maxConcurrentGpus());
		quota.setPriorityCeiling(ceiling);
		quota.setGpuHoursMonth(req.gpuHoursMonth());
		return view(quotaRepository.save(quota));
	}

	static QuotaView view(GpuQuota q) {
		return new QuotaView(q.getId(), q.getProjectId(), q.getComputeTargetId(), q.getMaxConcurrentGpus(),
				q.getPriorityCeiling(), q.getGpuHoursMonth());
	}
}

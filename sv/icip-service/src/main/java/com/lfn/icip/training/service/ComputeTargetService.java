package com.lfn.icip.training.service;

import java.util.List;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.lfn.icip.training.dto.TrainingDtos.TargetRequest;
import com.lfn.icip.training.dto.TrainingDtos.TargetView;
import com.lfn.icip.training.exception.TrainingException.ResourceNotFoundException;
import com.lfn.icip.training.exception.TrainingException.ValidationException;
import com.lfn.icip.training.executor.ExecutorClient;
import com.lfn.icip.training.model.ComputeTarget;
import com.lfn.icip.training.model.enums.TargetStatus;
import com.lfn.icip.training.repository.ComputeTargetRepository;

import lombok.RequiredArgsConstructor;

/** Compute target CRUD and connectivity test (MTaaS 4.6). Credentials are stored by reference only. */
@Service
@RequiredArgsConstructor
public class ComputeTargetService {

	private final ComputeTargetRepository repository;
	private final ExecutorClient executor;
	private final ObjectMapper mapper;

	@Transactional(readOnly = true)
	public List<TargetView> list() {
		return repository.findAll().stream().map(ComputeTargetService::view).toList();
	}

	@Transactional
	public TargetView create(TargetRequest req) {
		ComputeTarget t = new ComputeTarget();
		apply(t, req, true);
		return view(repository.save(t));
	}

	@Transactional
	public TargetView update(Long id, TargetRequest req) {
		ComputeTarget t = repository.findById(id).orElseThrow(() -> new ResourceNotFoundException("Compute target not found"));
		apply(t, req, false);
		return view(repository.save(t));
	}

	/** Connectivity test: /health, then /capacity. Updates status and last_checked_at. */
	@Transactional
	public boolean test(Long id) {
		ComputeTarget t = repository.findById(id).orElseThrow(() -> new ResourceNotFoundException("Compute target not found"));
		boolean ok = executor.health(t);
		if (ok) {
			t.setStatus(TargetStatus.HEALTHY);
			t.setLastCheckedAt(com.lfn.icip.training.util.TrainingUtil.now());
		}
		repository.save(t);
		return ok;
	}

	private void apply(ComputeTarget t, TargetRequest req, boolean creating) {
		if (creating && (req.name() == null || req.name().isBlank())) {
			throw new ValidationException("name is required");
		}
		if (creating && req.type() == null) {
			throw new ValidationException("type is required");
		}
		if (req.name() != null) {
			t.setName(req.name());
		}
		if (req.type() != null) {
			t.setType(req.type());
		}
		if (req.executorUrl() != null) {
			if (!req.executorUrl().startsWith("http://") && !req.executorUrl().startsWith("https://")) {
				throw new ValidationException("executorUrl must be an http(s) URL");
			}
			t.setExecutorUrl(req.executorUrl());
		} else if (creating) {
			throw new ValidationException("executorUrl is required");
		}
		if (req.config() != null) {
			try {
				t.setConfig(mapper.writeValueAsString(req.config()));
			} catch (Exception e) {
				throw new ValidationException("config is not serialisable");
			}
		}
		t.setCredentialRef(req.credentialRef() != null ? req.credentialRef() : t.getCredentialRef());
		if (req.enabled() != null) {
			t.setEnabled(req.enabled());
		}
	}

	static TargetView view(ComputeTarget t) {
		return new TargetView(t.getId(), t.getName(), t.getType(), t.getExecutorUrl(), t.getStatus(), t.getLastCheckedAt(),
				t.getEnabled(), t.getRowVersion());
	}
}

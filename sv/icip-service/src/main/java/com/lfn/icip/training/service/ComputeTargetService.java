package com.lfn.icip.training.service;

import java.time.LocalDateTime;
import java.util.List;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.lfn.icip.dataset.repository.ICIPDatasourceRepository;
import com.lfn.icip.training.dto.TrainingDtos.TargetHealthView;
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
	private final ICIPDatasourceRepository datasourceRepository;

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

	/**
	 * Live connectivity for normal users (the runtime card's Connected state): the same executor /health probe as {@link #test},
	 * but read-only. It does not change the stored status or last_checked_at; the admin test does that.
	 */
	@Transactional(readOnly = true)
	public TargetHealthView health(Long id) {
		ComputeTarget t = repository.findById(id).orElseThrow(() -> new ResourceNotFoundException("Compute target not found"));
		LocalDateTime checkedAt = com.lfn.icip.training.util.TrainingUtil.now();
		if (!Boolean.TRUE.equals(t.getEnabled())) {
			return new TargetHealthView(id, false, checkedAt, "Compute target is disabled");
		}
		try {
			return executor.health(t)
					? new TargetHealthView(id, true, checkedAt, null)
					: new TargetHealthView(id, false, checkedAt, "Executor did not respond to /health");
		} catch (RuntimeException e) {
			// The message can carry internal endpoints, so the user sees a generic reason.
			return new TargetHealthView(id, false, checkedAt, "Executor is unreachable");
		}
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
		if (req.connectionId() != null) {
			linkConnection(t, req.connectionId());
		}
	}

	/** 0 removes the link. A connection selects exactly one target, so it cannot be linked to two. */
	private void linkConnection(ComputeTarget t, Integer connectionId) {
		if (connectionId == 0) {
			t.setConnectionId(null);
			return;
		}
		if (connectionId < 0 || !datasourceRepository.existsById(connectionId)) {
			throw ValidationException.field("connectionId", "connection not found");
		}
		repository.findByConnectionId(connectionId).filter(other -> !other.getId().equals(t.getId())).ifPresent(other -> {
			throw ValidationException.field("connectionId", "connection is already linked to compute target " + other.getName());
		});
		t.setConnectionId(connectionId);
	}

	static TargetView view(ComputeTarget t) {
		return new TargetView(t.getId(), t.getName(), t.getType(), t.getExecutorUrl(), t.getStatus(), t.getLastCheckedAt(),
				t.getEnabled(), t.getRowVersion(), t.getConnectionId());
	}
}

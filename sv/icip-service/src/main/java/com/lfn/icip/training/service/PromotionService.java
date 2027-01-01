package com.lfn.icip.training.service;

import java.util.Optional;

import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.lfn.icip.training.dto.TrainingDtos.RegistrationView;
import com.lfn.icip.training.exception.TrainingException.InvalidStateTransitionException;
import com.lfn.icip.training.exception.TrainingException.ResourceNotFoundException;
import com.lfn.icip.training.model.TrainingRun;
import com.lfn.icip.training.model.TrainingRunEvent;
import com.lfn.icip.training.model.TrainingTemplate;
import com.lfn.icip.training.model.enums.RegistrationState;
import com.lfn.icip.training.model.enums.RunState;
import com.lfn.icip.training.repository.TrainingRunEventRepository;
import com.lfn.icip.training.repository.TrainingRunRepository;
import com.lfn.icip.training.repository.TrainingTemplateRepository;

import lombok.RequiredArgsConstructor;

/** Promote (eval gate must have passed) and registration retry (registry hand-off only, no redeploy). */
@Service
@RequiredArgsConstructor
public class PromotionService {

	private final TrainingRunRepository runRepository;
	private final TrainingRunEventRepository eventRepository;
	private final TrainingTemplateRepository templateRepository;
	private final ModelRegistryGateway gateway;
	private final TransactionTemplate tx;
	private final ObjectMapper mapper;

	/** Promotes a succeeded run to the model registry; the eval gate must have passed. */
	public RegistrationView promote(String runUuid) {
		TrainingRun run = runRepository.findByRunUuid(runUuid)
				.orElseThrow(() -> new ResourceNotFoundException("Run not found"));
		if (run.getState() != RunState.SUCCEEDED) {
			throw new InvalidStateTransitionException("Only a succeeded run can be promoted");
		}
		if (run.getRegistrationState() == RegistrationState.REGISTERED) {
			throw new InvalidStateTransitionException("Run is already registered");
		}
		// A run that failed its gate can still be promoted once a training:admin has approved it (NEEDS_REVIEW -> SUCCEEDED).
		if (!evalGatePassed(run) && !approvedByAdmin(run)) {
			throw new InvalidStateTransitionException("Evaluation gate has not passed");
		}
		return register(runUuid);
	}

	private boolean approvedByAdmin(TrainingRun run) {
		return eventRepository.findTopByRunIdAndTypeOrderBySequenceDesc(run.getId(), RunLifecycleService.APPROVED_EVENT)
				.isPresent();
	}

	/** Re-runs only the registry hand-off for a failed registration. */
	public RegistrationView retryRegistration(String runUuid) {
		TrainingRun run = runRepository.findByRunUuid(runUuid)
				.orElseThrow(() -> new ResourceNotFoundException("Run not found"));
		if (run.getState() != RunState.SUCCEEDED || run.getRegistrationState() != RegistrationState.FAILED) {
			throw new InvalidStateTransitionException("Registration retry needs a succeeded run with failed registration");
		}
		return register(runUuid);
	}

	/** Gates from the template's eval_gates; with no gates the run passes. Latest EVALUATION event decides. */
	private boolean evalGatePassed(TrainingRun run) {
		TrainingTemplate template = templateRepository.findById(run.getTemplateId()).orElse(null);
		if (template == null || template.getEvalGates() == null || template.getEvalGates().isBlank()) {
			return true;
		}
		Optional<TrainingRunEvent> evaluation = eventRepository.findTopByRunIdAndTypeOrderBySequenceDesc(run.getId(), "EVALUATION");
		if (evaluation.isEmpty() || evaluation.get().getPayload() == null) {
			return false;
		}
		try {
			JsonNode payload = mapper.readTree(evaluation.get().getPayload());
			return payload.path("passed").asBoolean(false);
		} catch (Exception e) {
			return false;
		}
	}

	private RegistrationView register(String runUuid) {
		tx.executeWithoutResult(s -> {
			TrainingRun r = runRepository.lockByRunUuid(runUuid).orElseThrow();
			r.setRegistrationState(RegistrationState.REGISTERING);
			r.setRegistrationFailure(null);
			runRepository.save(r);
		});
		TrainingRun snapshot = runRepository.findByRunUuid(runUuid).orElseThrow();
		String modelName = templateRepository.findById(snapshot.getTemplateId())
				.map(TrainingTemplate::getName).orElse("mtaas") + "-" + runUuid.substring(0, 8);
		try {
			long modelId = gateway.register(snapshot, modelName);
			return tx.execute(s -> {
				TrainingRun r = runRepository.lockByRunUuid(runUuid).orElseThrow();
				r.setRegistrationState(RegistrationState.REGISTERED);
				r.setRegisteredModelId(modelId);
				runRepository.save(r);
				return new RegistrationView(RegistrationState.REGISTERED, modelId, null);
			});
		} catch (RuntimeException e) {
			String reason = e.getMessage() == null ? "Registration failed" : e.getMessage();
			return tx.execute(s -> {
				TrainingRun r = runRepository.lockByRunUuid(runUuid).orElseThrow();
				r.setRegistrationState(RegistrationState.FAILED);
				r.setRegistrationFailure(reason.length() > 1024 ? reason.substring(0, 1024) : reason);
				runRepository.save(r);
				return new RegistrationView(RegistrationState.FAILED, null, reason);
			});
		}
	}
}

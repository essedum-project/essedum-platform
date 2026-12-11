package com.lfn.icip.training.service;

import org.springframework.stereotype.Component;

import com.lfn.icip.training.model.TrainingRun;

/** Placeholder until the model registry hand-off is confirmed. Registration fails with a clear reason. */
@Component
public class UnconfiguredModelRegistryGateway implements ModelRegistryGateway {

	@Override
	public long register(TrainingRun run, String modelName) {
		throw new IllegalStateException("Model registry hand-off is not configured for MTaaS yet");
	}
}

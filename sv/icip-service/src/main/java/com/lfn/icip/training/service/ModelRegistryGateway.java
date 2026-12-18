package com.lfn.icip.training.service;

import com.lfn.icip.training.model.TrainingRun;

/**
 * Hand-off to the existing model registry (MTaaS 4.3 promote / 4.13 registration retry).
 * The registry tables and API were not located in ICIP (doc open question 2); implement this interface
 * once they are confirmed and expose it as a bean.
 */
public interface ModelRegistryGateway {

	/** Registers the trained model for the run and returns the registry model id. Throws on failure. */
	long register(TrainingRun run, String modelName);
}

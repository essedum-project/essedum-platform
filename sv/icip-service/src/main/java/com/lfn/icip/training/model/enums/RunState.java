package com.lfn.icip.training.model.enums;

/** RunState: persisted as its name (VARCHAR). Design state diagram: "Retries loop back to the queue; only passing gates reach SUCCEEDED". */
public enum RunState {
	QUEUED,
	ADMITTED,
	RUNNING,
	/** Training finished (pod exited 0); evaluation gates decide SUCCEEDED or NEEDS_REVIEW. */
	EVALUATING,
	RETRYING,
	SUCCEEDED,
	FAILED,
	CANCELLED,
	NEEDS_REVIEW,
}

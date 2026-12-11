package com.lfn.icip.training.model.enums;

/** FailureType: persisted as its name (VARCHAR). */
public enum FailureType {
	FAILED_RETRYABLE,
	FAILED_PERMANENT,
	OOM,
	EVICTED,
	NODE_LOST,
	CANCELLED,
}

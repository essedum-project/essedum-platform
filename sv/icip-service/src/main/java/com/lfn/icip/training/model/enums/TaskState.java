package com.lfn.icip.training.model.enums;

import java.util.Locale;

/** Per-attempt state, persisted on run_attempt. */
public enum TaskState {
	PENDING, PREPARING, RUNNING, SUCCEEDED, FAILED, CANCELLED;

	/**
	 * Maps the executor's state (contract v1: PENDING, PREPARING, RUNNING, SUCCEEDED, FAILED_RETRYABLE,
	 * FAILED_PERMANENT, CANCELLED) and the legacy FAILED word to the attempt state. Unknown values stay PENDING.
	 */
	public static TaskState fromExecutor(String state) {
		if (state == null) {
			return PENDING;
		}
		return switch (state.trim().toUpperCase(Locale.ROOT)) {
			case "PREPARING" -> PREPARING;
			case "RUNNING" -> RUNNING;
			case "SUCCEEDED" -> SUCCEEDED;
			case "FAILED", "FAILED_RETRYABLE", "FAILED_PERMANENT" -> FAILED;
			case "CANCELLED" -> CANCELLED;
			default -> PENDING;
		};
	}
}

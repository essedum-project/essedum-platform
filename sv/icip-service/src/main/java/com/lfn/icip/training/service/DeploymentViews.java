package com.lfn.icip.training.service;

import java.time.LocalDateTime;
import java.time.ZoneOffset;

import com.lfn.icip.training.model.enums.RegistrationState;
import com.lfn.icip.training.model.enums.StepState;

/**
 * Maps internal run values to the deployment monitor's front-end vocabulary (shared-lib deployment-monitor.models.ts).
 * Internal run states are kept in the database; this class is only the projection for the /deployments routes.
 */
public final class DeploymentViews {

	private DeploymentViews() {
	}

	/**
	 * Deployment state from a run state (internal name or the UI name used by RunDetail).
	 * QUEUED, ADMITTED and RETRYING are DEPLOYING (waiting for, or starting, a container).
	 * RUNNING and EVALUATING are RUNNING. SUCCEEDED and NEEDS_REVIEW are COMPLETED. CANCELLED is STOPPED.
	 */
	public static String state(String runState) {
		if (runState == null) {
			return null;
		}
		return switch (runState) {
			case "QUEUED", "ADMITTED", "RETRYING" -> "DEPLOYING";
			case "RUNNING", "EVALUATING" -> "RUNNING";
			case "SUCCEEDED", "NEEDS_REVIEW" -> "COMPLETED";
			case "CANCELLED" -> "STOPPED";
			case "FAILED" -> "FAILED";
			default -> runState;
		};
	}

	/** Human status text shown next to the state. */
	public static String message(String runState, String failureReason) {
		if (runState == null) {
			return null;
		}
		return switch (runState) {
			case "QUEUED" -> "Waiting for GPU capacity";
			case "ADMITTED" -> "Starting container";
			case "RUNNING" -> "Container is running";
			case "EVALUATING" -> "Evaluating model";
			case "RETRYING" -> "Retrying after a failure";
			case "SUCCEEDED" -> "Training completed";
			case "NEEDS_REVIEW" -> "Evaluation gate failed; needs review";
			case "FAILED" -> failureReason != null ? failureReason : "Deployment failed";
			case "CANCELLED" -> "Stopped";
			default -> runState;
		};
	}

	/** Step state: PENDING, RUNNING, DONE (succeeded or skipped from cache), FAILED. */
	public static String stepState(StepState state) {
		if (state == null) {
			return "PENDING";
		}
		return switch (state) {
			case PENDING -> "PENDING";
			case RUNNING -> "RUNNING";
			case SUCCEEDED, SKIPPED -> "DONE";
			case FAILED -> "FAILED";
		};
	}

	/** Registration state: PENDING, REGISTERING, REGISTERED, FAILED. NOT_APPLICABLE means not registered yet. */
	public static String registrationState(RegistrationState state) {
		if (state == null || state == RegistrationState.NOT_APPLICABLE) {
			return "PENDING";
		}
		return state.name();
	}

	/** ISO-8601 UTC with a Z suffix. Run timestamps are stored in UTC (TrainingUtil.now). */
	public static String iso(LocalDateTime time) {
		return time == null ? null : time.atOffset(ZoneOffset.UTC).toInstant().toString();
	}
}

package com.lfn.icip.training.state;

import java.util.EnumMap;
import java.util.EnumSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import com.lfn.icip.training.exception.TrainingException.InvalidStateTransitionException;
import com.lfn.icip.training.model.enums.RunState;

/**
 * The only place run-state transitions are defined. Anything not in the table is rejected.
 * Every accepted transition must be persisted by the caller.
 *
 * Follows the design's state diagram ("Retries loop back to the queue; only passing gates reach SUCCEEDED"):
 * <ul>
 *   <li>RUNNING -> EVALUATING when training is done; EVALUATING -> SUCCEEDED only when the gates pass,
 *       EVALUATING -> NEEDS_REVIEW when a gate fails.</li>
 *   <li>Shaded (terminal) states: SUCCEEDED, NEEDS_REVIEW, FAILED, CANCELLED. Nothing leaves SUCCEEDED or CANCELLED.
 *       NEEDS_REVIEW leaves only to SUCCEEDED, by an explicit admin approval (training:admin). FAILED can be resumed
 *       by the owner (design: "resume manually" from a checkpoint).</li>
 *   <li>Stop (CANCELLED) is reachable from every open state.</li>
 * </ul>
 * Two transitions outside the diagram are kept because they are the design's failure rules:
 * ADMITTED -> FAILED (executor rejects the request, 4xx) and ADMITTED -> QUEUED (submit failure, 5xx or unreachable).
 */
public final class RunStateMachine {

	private static final Map<RunState, Set<RunState>> ALLOWED = new EnumMap<>(RunState.class);

	static {
		allow(RunState.QUEUED, RunState.ADMITTED, RunState.CANCELLED);
		allow(RunState.ADMITTED, RunState.QUEUED, RunState.RUNNING, RunState.RETRYING, RunState.FAILED, RunState.CANCELLED);
		allow(RunState.RUNNING, RunState.EVALUATING, RunState.RETRYING, RunState.FAILED, RunState.CANCELLED);
		allow(RunState.EVALUATING, RunState.SUCCEEDED, RunState.NEEDS_REVIEW, RunState.RETRYING, RunState.FAILED,
				RunState.CANCELLED);
		allow(RunState.RETRYING, RunState.QUEUED, RunState.FAILED, RunState.CANCELLED);
		// Manual resume from a checkpoint re-enters the queue.
		allow(RunState.FAILED, RunState.QUEUED);
		allow(RunState.SUCCEEDED);
		// Admin approval of a run whose evaluation gate failed (design: NEEDS_REVIEW -> SUCCEEDED, promotion allowed).
		allow(RunState.NEEDS_REVIEW, RunState.SUCCEEDED);
		allow(RunState.CANCELLED);
	}

	private RunStateMachine() {
	}

	private static void allow(RunState from, RunState... to) {
		ALLOWED.put(from, to.length == 0 ? EnumSet.noneOf(RunState.class) : EnumSet.copyOf(List.of(to)));
	}

	public static boolean canTransition(RunState from, RunState to) {
		return ALLOWED.getOrDefault(from, Set.of()).contains(to);
	}

	/** Throws 409 STATE_CONFLICT when the transition is not allowed. */
	public static void assertTransition(RunState from, RunState to) {
		if (!canTransition(from, to)) {
			throw new InvalidStateTransitionException("Illegal run transition " + from + " -> " + to);
		}
	}

	/** Terminal states never regress from executor or SDK events. FAILED is terminal for events; resume is an explicit action. */
	public static boolean isTerminal(RunState state) {
		return state == RunState.SUCCEEDED || state == RunState.FAILED || state == RunState.CANCELLED
				|| state == RunState.NEEDS_REVIEW;
	}

	/** States in which the run holds (or is about to hold) GPUs on its target. Design open question O4: EVALUATING counts. */
	public static boolean holdsGpus(RunState state) {
		return state == RunState.ADMITTED || state == RunState.RUNNING || state == RunState.EVALUATING;
	}
}

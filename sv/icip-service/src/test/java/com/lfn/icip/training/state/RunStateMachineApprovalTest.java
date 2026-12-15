package com.lfn.icip.training.state;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.util.EnumSet;
import java.util.List;

import org.junit.jupiter.api.Test;

import com.lfn.icip.training.exception.TrainingException.InvalidStateTransitionException;
import com.lfn.icip.training.model.enums.RunState;

/** NEEDS_REVIEW leaves only to SUCCEEDED (admin approval). Every other edge out of it is rejected. */
class RunStateMachineApprovalTest {

	@Test
	void needsReviewCanBeApprovedToSucceeded() {
		assertThat(RunStateMachine.canTransition(RunState.NEEDS_REVIEW, RunState.SUCCEEDED)).isTrue();
		RunStateMachine.assertTransition(RunState.NEEDS_REVIEW, RunState.SUCCEEDED);
	}

	@Test
	void needsReviewHasNoOtherExits() {
		for (RunState to : RunState.values()) {
			if (to == RunState.SUCCEEDED || to == RunState.NEEDS_REVIEW) {
				continue;
			}
			assertThat(RunStateMachine.canTransition(RunState.NEEDS_REVIEW, to))
					.as("NEEDS_REVIEW -> %s must be rejected", to).isFalse();
		}
	}

	@Test
	void approvalIsRejectedWithConflictForOtherStates() {
		assertThatThrownBy(() -> RunStateMachine.assertTransition(RunState.NEEDS_REVIEW, RunState.CANCELLED))
				.isInstanceOf(InvalidStateTransitionException.class);
	}

	@Test
	void succeededAndCancelledStillHaveNoExits() {
		EnumSet<RunState> exits = EnumSet.allOf(RunState.class);
		for (RunState from : List.of(RunState.SUCCEEDED, RunState.CANCELLED)) {
			for (RunState to : exits) {
				assertThat(RunStateMachine.canTransition(from, to)).as("%s -> %s", from, to).isFalse();
			}
		}
	}
}

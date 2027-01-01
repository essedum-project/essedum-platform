package com.lfn.icip.training.service;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.LocalDateTime;

import org.junit.jupiter.api.Test;

import com.lfn.icip.training.model.enums.RegistrationState;
import com.lfn.icip.training.model.enums.StepState;

/** The deployment monitor speaks the front end's vocabulary: DEPLOYING/RUNNING/COMPLETED/STOPPED/FAILED. */
class DeploymentViewsTest {

	@Test
	void runStatesMapToTheFrontEndDeploymentStates() {
		assertThat(DeploymentViews.state("QUEUED")).isEqualTo("DEPLOYING");
		assertThat(DeploymentViews.state("ADMITTED")).isEqualTo("DEPLOYING");
		assertThat(DeploymentViews.state("RETRYING")).isEqualTo("DEPLOYING");
		assertThat(DeploymentViews.state("RUNNING")).isEqualTo("RUNNING");
		assertThat(DeploymentViews.state("EVALUATING")).isEqualTo("RUNNING");
		assertThat(DeploymentViews.state("SUCCEEDED")).isEqualTo("COMPLETED");
		assertThat(DeploymentViews.state("NEEDS_REVIEW")).isEqualTo("COMPLETED");
		assertThat(DeploymentViews.state("CANCELLED")).isEqualTo("STOPPED");
		assertThat(DeploymentViews.state("FAILED")).isEqualTo("FAILED");
		assertThat(DeploymentViews.state(null)).isNull();
	}

	@Test
	void messageUsesTheFailureReasonWhenFailed() {
		assertThat(DeploymentViews.message("RUNNING", null)).isEqualTo("Container is running");
		assertThat(DeploymentViews.message("FAILED", "OOMKilled")).isEqualTo("OOMKilled");
		assertThat(DeploymentViews.message("FAILED", null)).isEqualTo("Deployment failed");
	}

	@Test
	void stepStatesMapToPendingRunningDoneFailed() {
		assertThat(DeploymentViews.stepState(StepState.PENDING)).isEqualTo("PENDING");
		assertThat(DeploymentViews.stepState(StepState.RUNNING)).isEqualTo("RUNNING");
		assertThat(DeploymentViews.stepState(StepState.SUCCEEDED)).isEqualTo("DONE");
		assertThat(DeploymentViews.stepState(StepState.SKIPPED)).isEqualTo("DONE");
		assertThat(DeploymentViews.stepState(StepState.FAILED)).isEqualTo("FAILED");
	}

	@Test
	void registrationNotApplicableIsPending() {
		assertThat(DeploymentViews.registrationState(RegistrationState.NOT_APPLICABLE)).isEqualTo("PENDING");
		assertThat(DeploymentViews.registrationState(RegistrationState.REGISTERING)).isEqualTo("REGISTERING");
		assertThat(DeploymentViews.registrationState(RegistrationState.REGISTERED)).isEqualTo("REGISTERED");
		assertThat(DeploymentViews.registrationState(RegistrationState.FAILED)).isEqualTo("FAILED");
	}

	@Test
	void timestampsEndInZ() {
		assertThat(DeploymentViews.iso(LocalDateTime.of(2026, 11, 20, 8, 33, 6))).isEqualTo("2026-11-20T08:33:06Z");
		assertThat(DeploymentViews.iso(null)).isNull();
	}
}

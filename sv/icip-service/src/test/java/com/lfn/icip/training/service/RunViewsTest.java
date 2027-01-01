package com.lfn.icip.training.service;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.Test;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.lfn.icip.training.model.enums.RunState;

class RunViewsTest {

	@Test
	void evaluatingIsShownAsRunning() {
		assertThat(RunViews.uiState(RunState.EVALUATING)).isEqualTo("RUNNING");
		assertThat(RunViews.uiState(RunState.NEEDS_REVIEW)).isEqualTo("NEEDS_REVIEW");
		assertThat(RunViews.uiState(RunState.QUEUED)).isEqualTo("QUEUED");
	}

	@Test
	void storedJsonObjectsBecomeMaps() {
		var map = RunViews.object(new ObjectMapper(), "{\"gpus\":2,\"cpu\":\"8\"}");
		assertThat(map).containsEntry("gpus", 2).containsEntry("cpu", "8");
		assertThat(RunViews.object(new ObjectMapper(), null)).isEmpty();
		assertThat(RunViews.object(new ObjectMapper(), "not json")).isEmpty();
	}
}

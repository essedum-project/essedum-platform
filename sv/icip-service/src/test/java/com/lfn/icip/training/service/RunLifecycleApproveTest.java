package com.lfn.icip.training.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.never;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.lfn.icip.training.exception.TrainingException.InvalidStateTransitionException;
import com.lfn.icip.training.model.TrainingRun;
import com.lfn.icip.training.model.TrainingRunEvent;
import com.lfn.icip.training.model.enums.RunState;
import com.lfn.icip.training.repository.ComputeTargetRepository;
import com.lfn.icip.training.repository.RunAttemptRepository;
import com.lfn.icip.training.repository.RunCheckpointRepository;
import com.lfn.icip.training.repository.TrainingRunEventRepository;
import com.lfn.icip.training.repository.TrainingRunRepository;
import com.lfn.icip.training.repository.TrainingTemplateRepository;

class RunLifecycleApproveTest {

	private TrainingRunRepository runRepository;
	private TrainingRunEventRepository eventRepository;
	private RunLifecycleService lifecycle;

	@BeforeEach
	void setUp() {
		runRepository = mock(TrainingRunRepository.class);
		eventRepository = mock(TrainingRunEventRepository.class);
		lifecycle = new RunLifecycleService(runRepository, mock(RunAttemptRepository.class),
				mock(RunCheckpointRepository.class), mock(TrainingTemplateRepository.class),
				mock(ComputeTargetRepository.class), eventRepository, new ObjectMapper());
	}

	private static TrainingRun run(RunState state) {
		TrainingRun run = new TrainingRun();
		run.setId(7L);
		run.setRunUuid("11111111-2222-3333-4444-555555555555");
		run.setState(state);
		return run;
	}

	@Test
	void approveMovesNeedsReviewToSucceededAndRecordsWhoAndWhy() {
		TrainingRun run = run(RunState.NEEDS_REVIEW);

		lifecycle.approve(run, "alice", "metrics acceptable");

		assertThat(run.getState()).isEqualTo(RunState.SUCCEEDED);
		ArgumentCaptor<TrainingRunEvent> captor = ArgumentCaptor.forClass(TrainingRunEvent.class);
		verify(eventRepository).save(captor.capture());
		TrainingRunEvent event = captor.getValue();
		assertThat(event.getType()).isEqualTo(RunLifecycleService.APPROVED_EVENT);
		assertThat(event.getSequence()).isEqualTo(1L);
		assertThat(event.getPayload()).contains("\"user\":\"alice\"").contains("metrics acceptable");
	}

	@Test
	void approveFromAnyOtherStateIsRejectedAndWritesNoEvent() {
		TrainingRun run = run(RunState.RUNNING);

		assertThatThrownBy(() -> lifecycle.approve(run, "alice", null))
				.isInstanceOf(InvalidStateTransitionException.class);
		assertThat(run.getState()).isEqualTo(RunState.RUNNING);
		verify(eventRepository, never()).save(any());
	}
}

package com.lfn.icip.training.service;

import static org.assertj.core.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import java.util.Map;
import java.util.Optional;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.Spy;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.context.ApplicationEventPublisher;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.lfn.icip.dataset.model.ICIPDataset;
import com.lfn.icip.dataset.service.impl.ICIPDatasetService;
import com.lfn.icip.training.dto.TrainingDtos.*;
import com.lfn.icip.training.event.RunWebSocketPublisher;
import com.lfn.icip.training.exception.TrainingException.ValidationException;
import com.lfn.icip.training.model.*;
import com.lfn.icip.training.model.enums.RunState;
import com.lfn.icip.training.model.enums.TargetStatus;
import com.lfn.icip.training.repository.*;

@ExtendWith(MockitoExtension.class)
class TrainingPipelineSubmissionTest {
	@Mock TrainingRunRepository runRepository;
	@Mock TrainingTemplateRepository templateRepository;
	@Mock ComputeTargetRepository targetRepository;
	@Mock QuotaService quotas;
	@Mock TrainingPipelineService pipelines;
	@Mock ICIPDatasetService datasetService;
	@Mock ApplicationEventPublisher events;
	@Mock RunWebSocketPublisher publisher;
	@Spy ObjectMapper mapper = new ObjectMapper();
	@InjectMocks TrainingRunService service;
	ICIPDataset dataset;

	@BeforeEach void setup() {
		dataset = new ICIPDataset();
		dataset.setId(1);
		var template = new TrainingTemplate();
		template.setId(7L);
		template.setVersion(1);
		template.setActive(true);
		template.setParamSchema("{\"type\":\"object\",\"required\":[\"template_only\"]}");
		var target = new ComputeTarget();
		target.setId(2L);
		target.setEnabled(true);
		target.setStatus(TargetStatus.HEALTHY);
		when(datasetService.getDatasetVisibleToOrg("data", "demo")).thenReturn(dataset);
		when(templateRepository.findByIdAndProjectId(7L, 42L)).thenReturn(Optional.of(template));
		when(targetRepository.findById(2L)).thenReturn(Optional.of(target));
	}

	private SubmitRunRequest request(PipelineExecution pipeline) {
		return new SubmitRunRequest(42L, 7L, 2L, "data", UserViewService.fingerprint(dataset),
				Map.of("epochs", 7), Map.of("gpus", 0), 50, "my-run", null, 1, "demo", null, null, pipeline);
	}

	@Test void submitsPipelineWithOwnParametersAndPersistsTheSnapshot() throws Exception {
		var quota = new GpuQuota();
		quota.setMaxConcurrentGpus(0);
		quota.setPriorityCeiling((short) 50);
		when(quotas.find(42L, 2L)).thenReturn(Optional.of(quota));
		var execution = new PipelineExecution("train", "train.py", "SCRIPT", null);
		var snapshot = new PipelineSnapshot("train", "train.py", "SCRIPT",
				"s3://bucket/42/run/snapshot/code/", "s3://bucket/42/run/snapshot/inputs/", "data.json");
		when(pipelines.snapshot(eq(42L), eq("demo"), anyString(), eq(execution), eq(dataset))).thenReturn(snapshot);

		var response = service.submit(request(execution), "user");

		assertThat(response.state()).isEqualTo(RunState.QUEUED);
		var saved = ArgumentCaptor.forClass(TrainingRun.class);
		verify(runRepository).save(saved.capture());
		assertThat(mapper.readValue(saved.getValue().getPipelineSnapshot(), PipelineSnapshot.class)).isEqualTo(snapshot);
		assertThat(saved.getValue().getParams()).isEqualTo("{\"epochs\":7}");
	}

	@Test void templateOnlySubmissionsStillEnforceTheirSchemaAndNeverStagePipelineFiles() {
		assertThatThrownBy(() -> service.submit(request(null), "user")).isInstanceOf(ValidationException.class);
		verifyNoInteractions(pipelines);
		verify(runRepository, never()).save(any());
	}
}

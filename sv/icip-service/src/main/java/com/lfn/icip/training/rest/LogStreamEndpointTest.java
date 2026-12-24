package com.lfn.icip.training.rest;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyBoolean;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Optional;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.data.domain.Page;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import com.lfn.icip.training.config.TrainingProperties;
import com.lfn.icip.training.dto.TrainingDtos.RunSummary;
import com.lfn.icip.training.exception.TrainingException.ExecutorUnavailableException;
import com.lfn.icip.training.exception.TrainingException.ResourceNotFoundException;
import com.lfn.icip.training.exception.TrainingGlobalExceptionHandler;
import com.lfn.icip.training.lineage.LineageService;
import com.lfn.icip.training.service.ContainerDeploymentMonitor;
import com.lfn.icip.training.service.DeploymentMonitorService;
import com.lfn.icip.training.service.MonitoringQueryService;
import com.lfn.icip.training.service.PromotionService;
import com.lfn.icip.training.service.TrainingRunService;
import com.lfn.icip.training.service.TrainingRunService.LogStream;
import com.lfn.icip.training.model.TrainingRun;
import com.lfn.icip.training.util.CallerProject;
import com.lfn.icip.training.util.LogStreamLimiter;
import com.lfn.icip.training.util.TrainingPermissions;

/** The HTTP contract of the two live-log endpoints: headers, body, and every error status. */
class LogStreamEndpointTest {

	private static final String RUN = "3f6c0d8e-0000-0000-0000-000000000001";

	private TrainingRunService runs;
	private ContainerDeploymentMonitor containers;
	private CallerProject caller;
	private TrainingProperties props;
	private MockMvc runApi;
	private MockMvc monitorApi;

	/** Tracks whether the controller closed the executor stream. */
	private static final class TrackedStream extends ByteArrayInputStream {
		boolean closed;

		TrackedStream(String text) {
			super(text.getBytes(StandardCharsets.UTF_8));
		}

		@Override
		public void close() throws IOException {
			closed = true;
			super.close();
		}
	}

	@BeforeEach
	void wire() {
		runs = mock(TrainingRunService.class);
		containers = mock(ContainerDeploymentMonitor.class);
		when(containers.openLogStream(any(), any(), anyBoolean())).thenReturn(Optional.empty());
		caller = mock(CallerProject.class);
		when(caller.require()).thenReturn(1L);
		props = new TrainingProperties();
		LogStreamLimiter limiter = new LogStreamLimiter(props);
		LogStreamResponder responder = new LogStreamResponder();

		TrainingRunController runController = new TrainingRunController(runs, mock(MonitoringQueryService.class),
				mock(PromotionService.class), mock(LineageService.class), caller, mock(TrainingPermissions.class), limiter,
				responder);
		runApi = MockMvcBuilders.standaloneSetup(runController).setControllerAdvice(new TrainingGlobalExceptionHandler())
				.addPlaceholderValue("icip.pathPrefix", "api/aip").build();

		TrainingMonitoringController monitorController = new TrainingMonitoringController(
				mock(DeploymentMonitorService.class), runs, caller, containers, limiter, responder);
		monitorApi = MockMvcBuilders.standaloneSetup(monitorController)
				.setControllerAdvice(new TrainingGlobalExceptionHandler()).addPlaceholderValue("icip.pathPrefix", "api/aip")
				.build();
	}

	private static TrainingRun run(long projectId) {
		TrainingRun r = new TrainingRun();
		r.setRunUuid(RUN);
		r.setProjectId(projectId);
		return r;
	}

	// ---- /runs/{id}/logs/stream ----------------------------------------------------------------------

	@Test
	void streamsTheLogAsUtf8PlainTextWithNoBufferingHeaders() throws Exception {
		TrackedStream body = new TrackedStream("epoch 1 loss=0.9\nepoch 2 loss=0.7 ✓\n");
		when(runs.openLogStream(RUN, 2, 200, true)).thenReturn(new LogStream(RUN, 2, body));

		MvcResult result = runApi.perform(get("/api/aip/training/runs/" + RUN + "/logs/stream")
				.param("attempt", "2").param("tail", "200").param("follow", "true")).andExpect(status().isOk())
				.andExpect(header().string("Content-Type", "text/plain;charset=UTF-8"))
				.andExpect(header().string("Cache-Control", "no-cache, no-transform"))
				.andExpect(header().string("X-Accel-Buffering", "no")).andExpect(header().string("X-Log-Attempt", "2"))
				.andReturn();

		assertThat(result.getResponse().getContentAsString(StandardCharsets.UTF_8))
				.isEqualTo("epoch 1 loss=0.9\nepoch 2 loss=0.7 ✓\n");
		assertThat(body.closed).as("the executor connection is closed when the response ends").isTrue();
	}

	@Test
	void defaultsToTheLatestAttemptNoFollowAndNoExplicitTail() throws Exception {
		when(runs.openLogStream(RUN, null, null, false)).thenReturn(new LogStream(RUN, 4, new TrackedStream("x")));

		runApi.perform(get("/api/aip/training/runs/" + RUN + "/logs/stream")).andExpect(status().isOk())
				.andExpect(header().string("X-Log-Attempt", "4")).andExpect(content().string("x"));
	}

	@Test
	void aRunOfAnotherProjectIs404AndNothingIsOpened() throws Exception {
		doThrow(new ResourceNotFoundException("Run not found")).when(runs).assertOwned(RUN, 1L);

		runApi.perform(get("/api/aip/training/runs/" + RUN + "/logs/stream")).andExpect(status().isNotFound())
				.andExpect(content().contentTypeCompatibleWith("application/problem+json"))
				.andExpect(jsonPath("$.code").value("NOT_FOUND"));

		verify(runs, never()).openLogStream(any(), any(), any(), anyBoolean());
	}

	@Test
	void noPodYetIs404WithTheNotFoundCodeSoClientsKeepWaiting() throws Exception {
		when(runs.openLogStream(eq(RUN), any(), any(), anyBoolean()))
				.thenThrow(new ResourceNotFoundException("No pod yet for this attempt"));

		runApi.perform(get("/api/aip/training/runs/" + RUN + "/logs/stream").param("follow", "true"))
				.andExpect(status().isNotFound()).andExpect(jsonPath("$.code").value("NOT_FOUND"))
				.andExpect(jsonPath("$.detail").value("No pod yet for this attempt"));
	}

	@Test
	void anUnreachableExecutorIs503AndRetryable() throws Exception {
		when(runs.openLogStream(eq(RUN), any(), any(), anyBoolean()))
				.thenThrow(new ExecutorUnavailableException("Executor unreachable for compute target 5"));

		runApi.perform(get("/api/aip/training/runs/" + RUN + "/logs/stream")).andExpect(status().isServiceUnavailable())
				.andExpect(jsonPath("$.retryable").value(true));
	}

	@Test
	void aFailureWhileOpeningStillReleasesTheStreamSlot() throws Exception {
		props.getLogStream().setMaxPerUser(1);
		when(runs.openLogStream(eq(RUN), any(), any(), anyBoolean()))
				.thenThrow(new ExecutorUnavailableException("down"));
		runApi.perform(get("/api/aip/training/runs/" + RUN + "/logs/stream")).andExpect(status().isServiceUnavailable());

		// with a limit of one, a leaked slot would make this request a 429 instead of a 503
		runApi.perform(get("/api/aip/training/runs/" + RUN + "/logs/stream")).andExpect(status().isServiceUnavailable());
	}

	@Test
	void overTheStreamLimitIs429WithoutTouchingTheExecutor() throws Exception {
		props.getLogStream().setMaxPerUser(0);

		runApi.perform(get("/api/aip/training/runs/" + RUN + "/logs/stream")).andExpect(status().isTooManyRequests())
				.andExpect(jsonPath("$.code").value("TOO_MANY_REQUESTS")).andExpect(jsonPath("$.retryable").value(true))
				.andExpect(jsonPath("$.title").value("Too many requests"));

		verify(runs, never()).openLogStream(any(), any(), any(), anyBoolean());
	}

	@Test
	void anInterruptedExecutorStreamEndsTheResponseWithoutAnError() throws Exception {
		InputStream broken = new InputStream() {
			int sent;

			@Override
			public int read() throws IOException {
				throw new UnsupportedOperationException();
			}

			@Override
			public int read(byte[] b, int off, int len) throws IOException {
				if (sent++ == 0) {
					byte[] first = "partial line\n".getBytes(StandardCharsets.UTF_8);
					System.arraycopy(first, 0, b, off, first.length);
					return first.length;
				}
				throw new IOException("connection reset");
			}
		};
		when(runs.openLogStream(eq(RUN), any(), any(), anyBoolean())).thenReturn(new LogStream(RUN, 1, broken));

		runApi.perform(get("/api/aip/training/runs/" + RUN + "/logs/stream").param("follow", "true"))
				.andExpect(status().isOk()).andExpect(content().string("partial line\n"));
	}

	// ---- /deployments/{id}/logs/stream ---------------------------------------------------------------

	@Test
	void theMonitorEndpointStreamsTheLatestRunOfTheDeployment() throws Exception {
		when(runs.findByUuid(RUN)).thenReturn(run(1L));
		when(runs.openLogStream(RUN, null, 500, true)).thenReturn(new LogStream(RUN, 1, new TrackedStream("trainer started\n")));

		monitorApi.perform(get("/api/aip/training/deployments/" + RUN + "/logs/stream").param("tail", "500")
				.param("follow", "true")).andExpect(status().isOk())
				.andExpect(header().string("Content-Type", "text/plain;charset=UTF-8"))
				.andExpect(header().string("X-Accel-Buffering", "no")).andExpect(content().string("trainer started\n"));
	}

	@Test
	void theMonitorEndpointIs403ForADeploymentOfAnotherProject() throws Exception {
		when(runs.findByUuid(RUN)).thenReturn(run(99L));

		monitorApi.perform(get("/api/aip/training/deployments/" + RUN + "/logs/stream")).andExpect(status().isForbidden())
				.andExpect(jsonPath("$.code").value("FORBIDDEN"));

		verify(runs, never()).openLogStream(any(), any(), any(), anyBoolean());
	}

	@Test
	void aNameWithNeitherContainerNorRunHasNoLogAndClientsAreToldNotToRetry() throws Exception {
		when(runs.findByUuid("my-container")).thenThrow(new ResourceNotFoundException("Run not found"));
		Page<RunSummary> empty = mock(Page.class);
		when(empty.isEmpty()).thenReturn(true);
		when(runs.list(eq(1L), any(), any(), any(), eq("my-container"), eq(0), eq(1))).thenReturn(empty);

		monitorApi.perform(get("/api/aip/training/deployments/my-container/logs/stream")).andExpect(status().isNotFound())
				.andExpect(jsonPath("$.code").value("LOGS_UNAVAILABLE")).andExpect(jsonPath("$.retryable").value(false))
				.andExpect(jsonPath("$.title").value("Logs unavailable"));

		verify(runs, never()).openLogStream(any(), any(), any(), anyBoolean());
	}

	@Test
	void aContainerDeploymentStreamsThePodLog() throws Exception {
		// Regression: "Deploy as Container" pipelines have no training run, and every log request used to be a 404.
		when(runs.findByUuid("test-model1")).thenThrow(new ResourceNotFoundException("Run not found"));
		TrackedStream body = new TrackedStream("Uvicorn running on http://0.0.0.0:8000\n");
		when(containers.openLogStream("test-model1", 500, true)).thenReturn(Optional.of(new LogStream("test-model1", 1, body)));

		monitorApi.perform(get("/api/aip/training/deployments/test-model1/logs/stream").param("tail", "500")
				.param("follow", "true")).andExpect(status().isOk())
				.andExpect(header().string("Content-Type", "text/plain;charset=UTF-8"))
				.andExpect(header().string("X-Accel-Buffering", "no"))
				.andExpect(content().string("Uvicorn running on http://0.0.0.0:8000\n"));

		assertThat(body.closed).as("the Kubernetes connection is closed when the response ends").isTrue();
		verify(runs, never()).openLogStream(any(), any(), any(), anyBoolean());
		verify(runs, never()).list(anyLong(), any(), any(), any(), any(), anyInt(), anyInt());
	}

	@Test
	void aContainerWhosePodIsNotReadyYetIs404WithTheNotFoundCodeSoClientsKeepWaiting() throws Exception {
		when(runs.findByUuid("test-model1")).thenThrow(new ResourceNotFoundException("Run not found"));
		when(containers.openLogStream("test-model1", null, true))
				.thenThrow(new ResourceNotFoundException("Container is not ready yet: ContainerCreating"));

		monitorApi.perform(get("/api/aip/training/deployments/test-model1/logs/stream").param("follow", "true"))
				.andExpect(status().isNotFound()).andExpect(jsonPath("$.code").value("NOT_FOUND"))
				.andExpect(jsonPath("$.detail").value("Container is not ready yet: ContainerCreating"));
	}

	@Test
	void aClusterThatRefusesPodLogsIs503NotASilent404() throws Exception {
		when(runs.findByUuid("test-model1")).thenThrow(new ResourceNotFoundException("Run not found"));
		when(containers.openLogStream(any(), any(), anyBoolean()))
				.thenThrow(new ExecutorUnavailableException("The cluster does not allow reading pod logs here"));

		monitorApi.perform(get("/api/aip/training/deployments/test-model1/logs/stream"))
				.andExpect(status().isServiceUnavailable()).andExpect(jsonPath("$.code").value("EXECUTOR_UNAVAILABLE"));
	}

	@Test
	void aFailureOpeningAContainerLogStillReleasesTheStreamSlot() throws Exception {
		props.getLogStream().setMaxPerUser(1);
		when(runs.findByUuid("test-model1")).thenThrow(new ResourceNotFoundException("Run not found"));
		when(containers.openLogStream(any(), any(), anyBoolean())).thenThrow(new ExecutorUnavailableException("down"));
		monitorApi.perform(get("/api/aip/training/deployments/test-model1/logs/stream"))
				.andExpect(status().isServiceUnavailable());

		// with a limit of one, a leaked slot would make this request a 429 instead of a 503
		monitorApi.perform(get("/api/aip/training/deployments/test-model1/logs/stream"))
				.andExpect(status().isServiceUnavailable());
	}

	@Test
	void aRunUuidIsNeverLookedUpAsAContainer() throws Exception {
		when(runs.findByUuid(RUN)).thenReturn(run(1L));
		when(runs.openLogStream(RUN, null, null, false)).thenReturn(new LogStream(RUN, 1, new TrackedStream("x")));

		monitorApi.perform(get("/api/aip/training/deployments/" + RUN + "/logs/stream")).andExpect(status().isOk());

		verify(containers, never()).openLogStream(any(), any(), anyBoolean());
	}

	@Test
	void aPipelineNameStreamsTheLogOfItsNewestRun() throws Exception {
		when(runs.findByUuid("LEOTST-M50915")).thenThrow(new ResourceNotFoundException("Run not found"));
		Page<RunSummary> page = mock(Page.class);
		when(page.isEmpty()).thenReturn(false);
		when(page.getContent()).thenReturn(List.of(new RunSummary(RUN, null, null, null, null, null, null, null, null, null,
				null, null, null, null, null, null, null, null, null)));
		when(runs.list(eq(1L), any(), any(), any(), eq("LEOTST-M50915"), eq(0), eq(1))).thenReturn(page);
		when(runs.openLogStream(RUN, null, 500, true)).thenReturn(new LogStream(RUN, 1, new TrackedStream("epoch 1\n")));

		monitorApi.perform(get("/api/aip/training/deployments/LEOTST-M50915/logs/stream").param("tail", "500")
				.param("follow", "true")).andExpect(status().isOk()).andExpect(content().string("epoch 1\n"));
	}

	@Test
	void aPipelineWithNoRunHasNoLog() throws Exception {
		when(runs.findByUuid("LEOTST-M50915")).thenThrow(new ResourceNotFoundException("Run not found"));
		Page<RunSummary> empty = mock(Page.class);
		when(empty.isEmpty()).thenReturn(true);
		when(runs.list(eq(1L), any(), any(), any(), eq("LEOTST-M50915"), eq(0), eq(1))).thenReturn(empty);

		monitorApi.perform(get("/api/aip/training/deployments/LEOTST-M50915/logs/stream")).andExpect(status().isNotFound())
				.andExpect(jsonPath("$.code").value("LOGS_UNAVAILABLE"));

		verify(runs, never()).openLogStream(any(), any(), any(), anyBoolean());
	}

	@Test
	void theMonitorEndpointAlsoEnforcesTheStreamLimit() throws Exception {
		props.getLogStream().setMaxPerUser(0);
		when(runs.findByUuid(RUN)).thenReturn(run(1L));

		monitorApi.perform(get("/api/aip/training/deployments/" + RUN + "/logs/stream"))
				.andExpect(status().isTooManyRequests());
	}

	@Test
	void aMissingProjectHeaderIsRejectedLikeEveryOtherMonitorRead() throws Exception {
		when(runs.findByUuid(RUN)).thenReturn(run(1L));
		when(caller.require()).thenThrow(
				com.lfn.icip.training.exception.TrainingException.ValidationException.field("Project", "Project header is required"));

		monitorApi.perform(get("/api/aip/training/deployments/" + RUN + "/logs/stream")).andExpect(status().isBadRequest());

		verify(runs, never()).openLogStream(any(), any(), any(), anyBoolean());
	}

}

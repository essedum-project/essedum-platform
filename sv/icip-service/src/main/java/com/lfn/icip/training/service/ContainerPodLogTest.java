package com.lfn.icip.training.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.InetSocketAddress;
import java.net.SocketTimeoutException;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.List;

import org.junit.jupiter.api.Test;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import com.lfn.icip.training.exception.TrainingException;
import com.lfn.icip.training.exception.TrainingException.ExecutorUnavailableException;
import com.lfn.icip.training.exception.TrainingException.ResourceNotFoundException;

/** Which pod a container deployment's log is read from, and how the Kubernetes answers map to client errors. */
class ContainerPodLogTest {

	private static final ObjectMapper MAPPER = new ObjectMapper();

	private static JsonNode pod(String name, String phase, String created, boolean terminating) throws Exception {
		String deleting = terminating ? ",\"deletionTimestamp\":\"2026-12-24T05:00:00Z\"" : "";
		return MAPPER.readTree("{\"metadata\":{\"name\":\"" + name + "\",\"creationTimestamp\":\"" + created + "\""
				+ deleting + "},\"status\":{\"phase\":\"" + phase + "\"}}");
	}

	@Test
	void noPodsMeansNothingToRead() {
		assertThat(ContainerDeploymentMonitor.logPod(List.of())).isNull();
	}

	@Test
	void theNewestPodWinsWhenAllAreRunning() throws Exception {
		JsonNode old = pod("app-old", "Running", "2026-12-24T01:00:00Z", false);
		JsonNode fresh = pod("app-new", "Running", "2026-12-24T04:00:00Z", false);

		assertThat(ContainerDeploymentMonitor.logPod(List.of(old, fresh)).path("metadata").path("name").asText())
				.isEqualTo("app-new");
	}

	@Test
	void aRunningPodBeatsANewerOneThatIsStillPending() throws Exception {
		// During a rollout the new pod is Pending; the old one is the one that still prints.
		JsonNode running = pod("app-old", "Running", "2026-12-24T01:00:00Z", false);
		JsonNode pending = pod("app-new", "Pending", "2026-12-24T04:00:00Z", false);

		assertThat(ContainerDeploymentMonitor.logPod(List.of(pending, running)).path("metadata").path("name").asText())
				.isEqualTo("app-old");
	}

	@Test
	void aTerminatingPodIsLastEvenWhenItIsTheNewest() throws Exception {
		JsonNode terminating = pod("app-old", "Running", "2026-12-24T05:00:00Z", true);
		JsonNode live = pod("app-new", "Running", "2026-12-24T01:00:00Z", false);

		assertThat(ContainerDeploymentMonitor.logPod(List.of(terminating, live)).path("metadata").path("name").asText())
				.isEqualTo("app-new");
	}

	private static JsonNode podWithContainer(String waitingReason, boolean hasLastTerminated) throws Exception {
		String last = hasLastTerminated ? ",\"lastState\":{\"terminated\":{\"exitCode\":1}}" : ",\"lastState\":{}";
		return MAPPER.readTree("{\"status\":{\"containerStatuses\":[{\"name\":\"app\",\"state\":{\"waiting\":{\"reason\":\""
				+ waitingReason + "\"}}" + last + "}]}}");
	}

	@Test
	void aCrashLoopingContainerWithAPreviousRunIsReadFromItsPreviousRun() throws Exception {
		assertThat(ContainerDeploymentMonitor.crashLooping(podWithContainer("CrashLoopBackOff", true), "app")).isTrue();
	}

	@Test
	void aCrashLoopWithNoPreviousRunOrAnotherWaitingReasonUsesTheCurrentLog() throws Exception {
		assertThat(ContainerDeploymentMonitor.crashLooping(podWithContainer("CrashLoopBackOff", false), "app")).isFalse();
		assertThat(ContainerDeploymentMonitor.crashLooping(podWithContainer("ContainerCreating", true), "app")).isFalse();
		assertThat(ContainerDeploymentMonitor.crashLooping(podWithContainer("CrashLoopBackOff", true), "other")).isFalse();
	}

	@Test
	void aContainerStillBeingCreatedIsNotFoundYetSoClientsKeepWaiting() {
		RuntimeException e = ContainerDeploymentMonitor.logOpenError(400, "container \"app\" is waiting to start: ContainerCreating");

		assertThat(e).isInstanceOf(ResourceNotFoundException.class);
		assertThat(e.getMessage()).contains("ContainerCreating");
		assertThat(((TrainingException) e).getCode()).isEqualTo("NOT_FOUND");
	}

	@Test
	void aPodThatJustWentAwayIsNotFoundYetWithAGenericMessage() {
		RuntimeException e = ContainerDeploymentMonitor.logOpenError(404, "");

		assertThat(e).isInstanceOf(ResourceNotFoundException.class);
		assertThat(e.getMessage()).isEqualTo("No pod yet for this deployment");
	}

	@Test
	void aMissingPodLogPermissionIs503WithAnActionableMessageNotAnotherSilent404() {
		for (int status : new int[] { 401, 403 }) {
			RuntimeException e = ContainerDeploymentMonitor.logOpenError(status, "forbidden");

			assertThat(e).isInstanceOf(ExecutorUnavailableException.class);
			assertThat(e.getMessage()).contains("pods/log");
		}
	}

	@Test
	void anyOtherKubernetesFailureIs503() {
		RuntimeException e = ContainerDeploymentMonitor.logOpenError(500, "boom");

		assertThat(e).isInstanceOf(ExecutorUnavailableException.class);
		assertThat(e.getMessage()).contains("500");
	}

	// ---- the stream itself: a quiet pod must not hold a request thread (and a stream slot) forever ------------

	/** A server that sends one line of log and then stays silent, like a pod with nothing more to print. */
	private HttpServer quietPod() throws IOException {
		HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
		server.createContext("/log", ex -> {
			ex.sendResponseHeaders(200, 0);
			OutputStream out = ex.getResponseBody();
			out.write("line one\n".getBytes(StandardCharsets.UTF_8));
			out.flush();
			try {
				Thread.sleep(5000);
			} catch (InterruptedException ignored) {
				Thread.currentThread().interrupt();
			}
			ex.close();
		});
		server.start();
		return server;
	}

	private static HttpURLConnection open(HttpServer server, int readTimeoutMs) throws IOException {
		HttpURLConnection conn = (HttpURLConnection) URI
				.create("http://127.0.0.1:" + server.getAddress().getPort() + "/log").toURL().openConnection();
		conn.setReadTimeout(readTimeoutMs);
		return conn;
	}

	private static String readAll(InputStream in) throws IOException {
		return new String(in.readAllBytes(), StandardCharsets.UTF_8);
	}

	@Test
	void aFollowedLogThatGoesQuietEndsCleanlyInsteadOfBlockingForever() throws Exception {
		HttpServer server = quietPod();
		try {
			HttpURLConnection conn = open(server, 300);
			InputStream body = new ContainerDeploymentMonitor.PodLogStream(conn, conn.getInputStream(), true,
					System.nanoTime() + 60_000_000_000L);

			long start = System.nanoTime();
			String text = readAll(body);

			assertThat(text).isEqualTo("line one\n");
			assertThat((System.nanoTime() - start) / 1_000_000).as("ended by the idle timeout, not by the server").isLessThan(3000);
			body.close();
		} finally {
			server.stop(0);
		}
	}

	@Test
	void aLogThatIsNotFollowedStillReportsAStalledReadAsAnError() throws Exception {
		HttpServer server = quietPod();
		try {
			HttpURLConnection conn = open(server, 300);
			InputStream body = new ContainerDeploymentMonitor.PodLogStream(conn, conn.getInputStream(), false, 0L);

			assertThatThrownBy(() -> readAll(body)).isInstanceOf(SocketTimeoutException.class);
			body.close();
		} finally {
			server.stop(0);
		}
	}

	@Test
	void aFollowedLogEndsAtItsMaximumAgeEvenWhileTheServerKeepsTalking() throws Exception {
		HttpServer server = quietPod();
		try {
			HttpURLConnection conn = open(server, 5000);
			// a deadline that has already passed
			InputStream body = new ContainerDeploymentMonitor.PodLogStream(conn, conn.getInputStream(), true,
					System.nanoTime() - 1_000_000L);

			assertThat(body.read(new byte[64], 0, 64)).isEqualTo(-1);
			body.close();
		} finally {
			server.stop(0);
		}
	}

	@Test
	void closingAFollowedLogDoesNotWaitForTheServerToFinish() throws Exception {
		HttpServer server = quietPod();
		try {
			HttpURLConnection conn = open(server, 5000);
			InputStream body = new ContainerDeploymentMonitor.PodLogStream(conn, conn.getInputStream(), true,
					System.nanoTime() + 60_000_000_000L);
			assertThat(body.read()).isEqualTo('l');

			long start = System.nanoTime();
			body.close();

			assertThat((System.nanoTime() - start) / 1_000_000).as("close disconnects the socket").isLessThan(2000);
		} finally {
			server.stop(0);
		}
	}
}

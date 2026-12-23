package com.lfn.icip.training.executor;

import java.io.FilterInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.SocketTimeoutException;
import java.net.URI;
import java.time.Duration;
import java.util.List;
import java.util.Optional;
import java.util.function.Supplier;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.stereotype.Component;
import org.springframework.web.reactive.function.client.WebClient;
import org.springframework.web.reactive.function.client.WebClientRequestException;
import org.springframework.web.reactive.function.client.WebClientResponseException;

import com.lfn.icip.training.config.TrainingProperties;
import com.lfn.icip.training.exception.TrainingException.ExecutorUnavailableException;
import com.lfn.icip.training.executor.ExecutorDtos.Capacity;
import com.lfn.icip.training.executor.ExecutorDtos.ClusterInfo;
import com.lfn.icip.training.executor.ExecutorDtos.CreateTaskRequest;
import com.lfn.icip.training.executor.ExecutorDtos.CreateTaskResponse;
import com.lfn.icip.training.executor.ExecutorDtos.ListTasksResponse;
import com.lfn.icip.training.executor.ExecutorDtos.TaskSummary;
import com.lfn.icip.training.executor.ExecutorDtos.StatusResponse;
import com.lfn.icip.training.model.ComputeTarget;

import io.github.resilience4j.retry.Retry;
import io.github.resilience4j.retry.RetryConfig;
import io.github.resilience4j.retry.RetryRegistry;

/**
 * Contract v1 client for the K8s GPU training executor (paths and auth as in py-job-k8s-training-executer).
 * Every call except /health carries {@code Authorization: Bearer <executorServiceToken>}.
 * Resilience4j: the per-target circuit breaker wraps every call; GETs (idempotent) additionally retry up to
 * 3 attempts on transport errors and 5xx. POSTs never retry, so a retried stop or create cannot double-act.
 * A 4xx other than 404 is a request bug, not an executor outage, so it does not trip the breaker.
 */
@Component
public class K8sGpuExecutorClient implements ExecutorClient {

	private static final Logger log = LoggerFactory.getLogger(K8sGpuExecutorClient.class);
	private static final String HEALTH_PATH = "/health";
	/** Marks "connected, request sent, no response bytes yet" while opening a followed log stream. */
	private static final int SILENT_POD = -2;

	private final WebClient webClient;
	private final TrainingProperties props;
	private final ExecutorCircuitBreaker breaker;
	private final Retry getRetry;

	public K8sGpuExecutorClient(@Qualifier("trainingExecutorWebClient") WebClient webClient,
			TrainingProperties props, ExecutorCircuitBreaker breaker) {
		this.webClient = webClient;
		this.props = props;
		this.breaker = breaker;
		RetryConfig retryConfig = RetryConfig.custom()
				.maxAttempts(3)
				.waitDuration(Duration.ofMillis(200))
				.retryOnException(K8sGpuExecutorClient::isTransient)
				.build();
		this.getRetry = RetryRegistry.of(retryConfig).retry("training-executor-get");
	}

	@Override
	public CreateTaskResponse createTask(ComputeTarget target, CreateTaskRequest request) {
		return call(target, HttpMethod.POST, "/training/runs", request, CreateTaskResponse.class, false).orElseThrow(
				() -> new ExecutorUnavailableException("Executor returned no task for run " + request.runId()));
	}

	@Override
	public Optional<StatusResponse> getStatus(ComputeTarget target, String taskId) {
		return call(target, HttpMethod.GET, "/training/runs/" + taskId + "/status", null, StatusResponse.class, true);
	}

	@Override
	public void stopTask(ComputeTarget target, String taskId) {
		call(target, HttpMethod.POST, "/training/runs/" + taskId + "/stop", null, String.class, false);
	}

	@Override
	public String logs(ComputeTarget target, String taskId, int tail, boolean follow) {
		String path = "/training/runs/" + taskId + "/logs?tail=" + tail + "&follow=" + follow;
		return call(target, HttpMethod.GET, path, null, String.class, true).orElse("");
	}

	/**
	 * Streams the executor's {@code GET /training/runs/<taskId>/logs} to the caller without buffering.
	 * <p>
	 * This deliberately does not use the WebClient above: its response timeout (10s) would cut a followed stream that is
	 * quiet between epochs, and a servlet thread that pipes the stream wants a plain blocking InputStream. The call
	 * still goes through the same circuit breaker and sends the same bearer token. It is not retried here; the UI
	 * reconnects with a backoff, and a half-read stream cannot be replayed anyway.
	 * <p>
	 * Outcomes: 2xx returns the stream; 404 returns empty (no pod yet); 5xx and transport errors throw
	 * {@link ExecutorUnavailableException} and count against the breaker; another 4xx is a request bug and throws
	 * {@link IllegalStateException} without tripping it, like {@link #call}. A followed stream whose pod has written
	 * nothing within the idle timeout is not an outage: it yields an empty stream and the client reconnects.
	 */
	@Override
	public Optional<InputStream> openLogStream(ComputeTarget target, String taskId, int tail, boolean follow) {
		breaker.assertClosed(target.getId());
		String path = "/training/runs/" + taskId + "/logs?tail=" + tail + "&follow=" + follow;
		TrainingProperties.LogStream cfg = props.getLogStream();
		HttpURLConnection conn = null;
		int status;
		try {
			conn = (HttpURLConnection) URI.create(baseUrl(target) + path).toURL().openConnection();
			conn.setRequestMethod("GET");
			conn.setInstanceFollowRedirects(false);
			conn.setConnectTimeout(millis(props.getExecutorConnectTimeout()));
			// Per-read timeout: the longest the executor may stay silent before the stream is ended.
			conn.setReadTimeout(millis(cfg.getIdleTimeout()));
			conn.setRequestProperty(HttpHeaders.ACCEPT, "text/plain");
			String token = props.getExecutorServiceToken();
			if (token != null && !token.isBlank()) {
				conn.setRequestProperty(HttpHeaders.AUTHORIZATION, "Bearer " + token);
			}
			conn.connect();
			try {
				status = conn.getResponseCode();
			} catch (SocketTimeoutException silent) {
				if (!follow) {
					throw silent;
				}
				status = SILENT_POD;
			}
		} catch (IOException | RuntimeException e) {
			closeQuietly(conn);
			breaker.recordFailure(target.getId(), e);
			log.warn("Executor call GET {} failed: {}", path, e.getClass().getSimpleName());
			throw new ExecutorUnavailableException("Executor unreachable for compute target " + target.getId());
		}

		if (status == SILENT_POD) {
			breaker.recordSuccess(target.getId());
			closeQuietly(conn);
			return Optional.of(InputStream.nullInputStream());
		}
		if (status >= 200 && status < 300) {
			InputStream body;
			try {
				body = conn.getInputStream();
			} catch (IOException e) {
				closeQuietly(conn);
				breaker.recordFailure(target.getId(), e);
				log.warn("Executor call GET {} failed: {}", path, e.getClass().getSimpleName());
				throw new ExecutorUnavailableException("Executor unreachable for compute target " + target.getId());
			}
			breaker.recordSuccess(target.getId());
			long deadline = follow ? System.nanoTime() + cfg.getMaxDuration().toNanos() : 0L;
			return Optional.of(new LogInputStream(conn, body, follow, deadline));
		}
		closeQuietly(conn);
		if (status == 404) {
			breaker.recordSuccess(target.getId());
			return Optional.empty();
		}
		if (status >= 500) {
			breaker.recordFailure(target.getId(), new IOException("Executor error " + status));
			throw new ExecutorUnavailableException("Executor error " + status + " on " + path);
		}
		breaker.recordSuccess(target.getId());
		throw new IllegalStateException("Executor rejected GET " + path + ": " + status);
	}

	private static int millis(Duration d) {
		return (int) Math.min(Integer.MAX_VALUE, Math.max(1L, d.toMillis()));
	}

	private static void closeQuietly(HttpURLConnection conn) {
		if (conn != null) {
			conn.disconnect();
		}
	}

	/**
	 * The executor's response body. Closing it disconnects the socket (a followed stream never ends on its own, so a
	 * normal close would otherwise wait for it). When following, an idle timeout or the maximum age ends the stream
	 * with a normal end-of-file instead of an error, because the client is expected to reconnect.
	 */
	private static final class LogInputStream extends FilterInputStream {

		private final HttpURLConnection conn;
		private final boolean follow;
		private final long deadlineNanos;

		LogInputStream(HttpURLConnection conn, InputStream in, boolean follow, long deadlineNanos) {
			super(in);
			this.conn = conn;
			this.follow = follow;
			this.deadlineNanos = deadlineNanos;
		}

		@Override
		public int read() throws IOException {
			byte[] one = new byte[1];
			int n = read(one, 0, 1);
			return n < 0 ? -1 : one[0] & 0xff;
		}

		@Override
		public int read(byte[] b, int off, int len) throws IOException {
			if (follow && System.nanoTime() - deadlineNanos >= 0) {
				return -1;
			}
			try {
				return in.read(b, off, len);
			} catch (SocketTimeoutException idle) {
				if (follow) {
					return -1;
				}
				throw idle;
			}
		}

		@Override
		public void close() throws IOException {
			conn.disconnect();
			try {
				in.close();
			} catch (IOException ignored) {
				// the socket is already gone; nothing useful to report
			}
		}
	}

	@Override
	public List<TaskSummary> listTasks(ComputeTarget target) {
		return call(target, HttpMethod.GET, "/training/runs", null, ListTasksResponse.class, true)
				.map(ListTasksResponse::tasks).orElse(List.of());
	}

	@Override
	public Capacity capacity(ComputeTarget target) {
		return call(target, HttpMethod.GET, "/capacity", null, Capacity.class, true).orElseThrow(
				() -> new ExecutorUnavailableException("Executor returned no capacity for target " + target.getId()));
	}

	@Override
	public ClusterInfo clusterInfo(ComputeTarget target) {
		return call(target, HttpMethod.GET, "/cluster/info", null, ClusterInfo.class, true).orElseThrow(
				() -> new ExecutorUnavailableException("Executor returned no cluster info for target " + target.getId()));
	}

	@Override
	public boolean health(ComputeTarget target) {
		try {
			return call(target, HttpMethod.GET, HEALTH_PATH, null, String.class, true).isPresent();
		} catch (ExecutorUnavailableException e) {
			return false;
		}
	}

	private <T> Optional<T> call(ComputeTarget target, HttpMethod method, String path, Object body, Class<T> type,
			boolean idempotent) {
		breaker.assertClosed(target.getId());
		String url = baseUrl(target) + path;
		Supplier<T> exchange = () -> exchangeOnce(url, path, method, body, type);
		try {
			T result = idempotent ? Retry.decorateSupplier(getRetry, exchange).get() : exchange.get();
			breaker.recordSuccess(target.getId());
			return Optional.ofNullable(result);
		} catch (WebClientResponseException.NotFound e) {
			breaker.recordSuccess(target.getId());
			return Optional.empty();
		} catch (WebClientResponseException e) {
			if (e.getStatusCode().is5xxServerError()) {
				breaker.recordFailure(target.getId(), e);
				throw new ExecutorUnavailableException("Executor error " + e.getStatusCode().value() + " on " + path);
			}
			breaker.recordSuccess(target.getId());
			throw new IllegalStateException("Executor rejected " + method + " " + path + ": " + e.getStatusCode().value(), e);
		} catch (RuntimeException e) {
			breaker.recordFailure(target.getId(), e);
			log.warn("Executor call {} {} failed: {}", method, path, e.getClass().getSimpleName());
			throw new ExecutorUnavailableException("Executor unreachable for compute target " + target.getId());
		}
	}

	/** One HTTP exchange. Throws the raw WebClient exception so the retry predicate can inspect it. */
	private <T> T exchangeOnce(String url, String path, HttpMethod method, Object body, Class<T> type) {
		WebClient.RequestBodySpec spec = webClient.method(method).uri(url);
		String token = props.getExecutorServiceToken();
		if (!HEALTH_PATH.equals(path) && token != null && !token.isBlank()) {
			spec = spec.header(HttpHeaders.AUTHORIZATION, "Bearer " + token);
		}
		WebClient.RequestHeadersSpec<?> ready = body == null ? spec : spec.bodyValue(body);
		return ready.retrieve().bodyToMono(type).block(props.getExecutorReadTimeout().plusSeconds(1));
	}

	/** Transport failures and 5xx are transient; 4xx and 404 are not. */
	static boolean isTransient(Throwable e) {
		return e instanceof WebClientRequestException
				|| (e instanceof WebClientResponseException w && w.getStatusCode().is5xxServerError());
	}

	private String baseUrl(ComputeTarget target) {
		String url = target.getExecutorUrl() != null && !target.getExecutorUrl().isBlank()
				? target.getExecutorUrl() : props.getDefaultExecutorUrl();
		return url.endsWith("/") ? url.substring(0, url.length() - 1) : url;
	}
}

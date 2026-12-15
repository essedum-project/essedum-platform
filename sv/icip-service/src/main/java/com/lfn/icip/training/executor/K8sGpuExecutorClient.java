package com.lfn.icip.training.executor;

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

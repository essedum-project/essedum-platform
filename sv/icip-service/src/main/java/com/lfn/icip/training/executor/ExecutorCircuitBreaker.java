package com.lfn.icip.training.executor;

import java.util.concurrent.TimeUnit;

import org.springframework.stereotype.Component;

import com.lfn.icip.training.config.TrainingProperties;
import com.lfn.icip.training.exception.TrainingException.ExecutorUnavailableException;

import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerConfig;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;

/**
 * One Resilience4j circuit breaker per compute target. Opens after N consecutive transient failures
 * (count-based window of N, all failed) and stays open for the configured wait, then lets one probe through (half-open).
 * Only transient failures (transport errors, 5xx) are recorded; a 4xx from the executor means the call reached it.
 */
@Component
public class ExecutorCircuitBreaker {

	private static final String PREFIX = "training-executor-";

	private final CircuitBreakerRegistry registry;

	public ExecutorCircuitBreaker(TrainingProperties props) {
		CircuitBreakerConfig config = CircuitBreakerConfig.custom()
				.slidingWindowType(CircuitBreakerConfig.SlidingWindowType.COUNT_BASED)
				.slidingWindowSize(props.getCircuitFailureThreshold())
				.minimumNumberOfCalls(props.getCircuitFailureThreshold())
				.failureRateThreshold(100f)
				.waitDurationInOpenState(props.getCircuitOpenDuration())
				.permittedNumberOfCallsInHalfOpenState(1)
				.automaticTransitionFromOpenToHalfOpenEnabled(true)
				.build();
		this.registry = CircuitBreakerRegistry.of(config);
	}

	private CircuitBreaker breaker(Long targetId) {
		return registry.circuitBreaker(PREFIX + targetId);
	}

	/** Fails fast when the breaker is open; in half-open only the permitted probe calls get through. */
	public void assertClosed(Long targetId) {
		if (!breaker(targetId).tryAcquirePermission()) {
			throw new ExecutorUnavailableException("Executor circuit is open for compute target " + targetId);
		}
	}

	public boolean isOpen(Long targetId) {
		return breaker(targetId).getState() == CircuitBreaker.State.OPEN;
	}

	public void recordSuccess(Long targetId) {
		breaker(targetId).onSuccess(0, TimeUnit.NANOSECONDS);
	}

	public void recordFailure(Long targetId, Throwable cause) {
		breaker(targetId).onError(0, TimeUnit.NANOSECONDS, cause);
	}
}

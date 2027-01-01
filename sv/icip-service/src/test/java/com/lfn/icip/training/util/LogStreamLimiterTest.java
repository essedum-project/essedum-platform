package com.lfn.icip.training.util;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import org.junit.jupiter.api.Test;

import com.lfn.icip.training.config.TrainingProperties;
import com.lfn.icip.training.exception.TrainingException.TooManyRequestsException;

class LogStreamLimiterTest {

	private static LogStreamLimiter limiter(int perUser, int total) {
		TrainingProperties props = new TrainingProperties();
		props.getLogStream().setMaxPerUser(perUser);
		props.getLogStream().setMaxTotal(total);
		return new LogStreamLimiter(props);
	}

	@Test
	void refusesAUserOverTheirLimitWithout429ForOthers() {
		LogStreamLimiter limiter = limiter(2, 10);
		LogStreamLimiter.Permit first = limiter.acquire("alice");
		limiter.acquire("alice");

		assertThatThrownBy(() -> limiter.acquire("alice")).isInstanceOf(TooManyRequestsException.class)
				.hasMessageContaining("2 live log streams");
		// another user is unaffected, and the refused attempt did not leak a slot
		limiter.acquire("bob");
		assertThat(limiter.open()).isEqualTo(3);

		first.close();
		limiter.acquire("alice");
	}

	@Test
	void byDefaultNoLimitApplies() {
		// a viewer must never be refused: with the default configuration any number of streams is granted
		LogStreamLimiter limiter = new LogStreamLimiter(new TrainingProperties());

		for (int i = 0; i < 500; i++) {
			limiter.acquire("alice");
		}

		assertThat(limiter.open()).isEqualTo(500);
	}

	@Test
	void refusesOnceTheInstanceIsFull() {
		LogStreamLimiter limiter = limiter(5, 2);
		limiter.acquire("alice");
		limiter.acquire("bob");

		assertThatThrownBy(() -> limiter.acquire("carol")).isInstanceOf(TooManyRequestsException.class)
				.hasMessageContaining("server");
		assertThat(limiter.open()).isEqualTo(2);
	}

	@Test
	void closingAPermitTwiceReleasesOnlyOneSlot() {
		LogStreamLimiter limiter = limiter(2, 10);
		LogStreamLimiter.Permit a = limiter.acquire("alice");
		limiter.acquire("alice");

		a.close();
		a.close();

		assertThat(limiter.open()).isEqualTo(1);
		// alice holds one, so exactly one more fits
		limiter.acquire("alice");
		assertThatThrownBy(() -> limiter.acquire("alice")).isInstanceOf(TooManyRequestsException.class);
	}

	@Test
	void tooManyRequestsIsA429ThatTheUiMayRetry() {
		TooManyRequestsException e = new TooManyRequestsException("x");

		assertThat(e.getStatus().value()).isEqualTo(429);
		assertThat(e.getCode()).isEqualTo("TOO_MANY_REQUESTS");
		assertThat(e.isRetryable()).isTrue();
	}
}

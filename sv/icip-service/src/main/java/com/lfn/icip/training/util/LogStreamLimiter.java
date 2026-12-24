package com.lfn.icip.training.util;

import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import com.lfn.ai.comm.lib.util.ICIPUtils;
import com.lfn.icip.training.config.TrainingProperties;
import com.lfn.icip.training.exception.TrainingException.TooManyRequestsException;

/**
 * Caps the live log streams one ICIP instance serves. A stream holds a request thread and a connection to the
 * executor for as long as it is open, so a few browser tabs (or a runaway client) must not be able to take them all.
 * Limits are per user and in total ({@code essedum.training.log-stream.*}); a request over a limit gets 429 and the
 * client retries later. Take a permit on the request thread (the user comes from the security context) and close it
 * when the stream ends.
 */
@Component
public class LogStreamLimiter {

	private final TrainingProperties props;
	private final Map<String, Integer> perUser = new ConcurrentHashMap<>();
	private final AtomicInteger total = new AtomicInteger();

	@Value("${security.claim:#{null}}")
	private String claim;

	public LogStreamLimiter(TrainingProperties props) {
		this.props = props;
	}

	/** A permit for the current user, or 429 when they (or the instance) already hold the maximum. */
	public Permit acquire() {
		String user = ICIPUtils.getUser(claim);
		return acquire(user == null ? "anonymous" : user);
	}

	Permit acquire(String user) {
		TrainingProperties.LogStream cfg = props.getLogStream();
		if (total.incrementAndGet() > cfg.getMaxTotal()) {
			total.decrementAndGet();
			throw new TooManyRequestsException("Too many live log streams are open on the server. Try again shortly.");
		}
		boolean[] granted = { false };
		perUser.compute(user, (k, held) -> {
			int n = held == null ? 0 : held;
			if (n >= cfg.getMaxPerUser()) {
				return held;
			}
			granted[0] = true;
			return n + 1;
		});
		if (!granted[0]) {
			total.decrementAndGet();
			throw new TooManyRequestsException("You already have " + cfg.getMaxPerUser()
					+ " live log streams open. Close one (for example another tab) and try again.");
		}
		return new Permit(user);
	}

	/** Number of streams currently open on this instance. */
	int open() {
		return total.get();
	}

	/** One held stream slot. Closing it more than once releases it only once. */
	public final class Permit implements AutoCloseable {
		private final String user;
		private final AtomicBoolean released = new AtomicBoolean();

		private Permit(String user) {
			this.user = user;
		}

		@Override
		public void close() {
			if (released.compareAndSet(false, true)) {
				perUser.compute(user, (k, held) -> held == null || held <= 1 ? null : held - 1);
				total.decrementAndGet();
			}
		}
	}
}

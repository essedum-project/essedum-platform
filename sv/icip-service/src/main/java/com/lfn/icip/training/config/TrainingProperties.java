package com.lfn.icip.training.config;

import java.time.Duration;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

import lombok.Getter;
import lombok.Setter;

/** Tunables for MTaaS training, bound from {@code essedum.training.*} in application.yml. */
@Getter
@Setter
@Component
@ConfigurationProperties(prefix = "essedum.training")
public class TrainingProperties {

	/** Public base URL of ICIP, used to build the executor callback URL. */
	private String callbackBaseUrl = "http://icip-service:8082";

	/** Default executor URL when a compute target has none (icip.container.training.executor.url). */
	private String defaultExecutorUrl = "http://py-job-k8s-training-executer:5010";

	/** Bearer token sent as Authorization on every outbound executor call except /health. Injected from the environment. */
	private String executorServiceToken = "";

	private Duration executorConnectTimeout = Duration.ofSeconds(3);
	private Duration executorReadTimeout = Duration.ofSeconds(10);

	/** Circuit breaker per compute target. */
	private int circuitFailureThreshold = 3;
	private Duration circuitOpenDuration = Duration.ofMinutes(1);

	/** Capacity cache TTL. */
	private Duration capacityTtl = Duration.ofSeconds(30);

	/** Target stays UNREACHABLE this long before admins are expected to act; runs are held, not failed. */
	private Duration unreachableAfter = Duration.ofMinutes(15);

	private final Admission admission = new Admission();
	private final Poller poller = new Poller();
	private final Reconciler reconciler = new Reconciler();
	private final Health health = new Health();
	private final Checkpoint checkpoint = new Checkpoint();
	private final Retention retention = new Retention();
	private final LogStream logStream = new LogStream();

	@Getter
	@Setter
	public static class Admission {
		private long intervalMs = 5000;
		private long initialDelayMs = 10000;
	}

	@Getter
	@Setter
	public static class Poller {
		private long intervalMs = 10000;
		private long initialDelayMs = 15000;
	}

	@Getter
	@Setter
	public static class Reconciler {
		private long intervalMs = 60000;
		private long initialDelayMs = 30000;
		/** A running/admitted run with no event for this long is checked against the executor. */
		private Duration staleAfter = Duration.ofMinutes(5);
	}

	@Getter
	@Setter
	public static class Health {
		private long intervalMs = 300000;
		private long initialDelayMs = 20000;
	}

	@Getter
	@Setter
	public static class Checkpoint {
		/** Newest N checkpoints kept per run (plus best and final). */
		private int keepLast = 3;
	}

	@Getter
	@Setter
	public static class Retention {
		/** Spring cron, default 02:15 nightly. */
		private String cron = "0 15 2 * * *";
	}

	/**
	 * Live training-log streaming ({@code essedum.training.log-stream.*}). These bound how long and how many
	 * streams one ICIP instance holds open, since each stream occupies a request thread and an executor connection.
	 */
	@Getter
	@Setter
	public static class LogStream {
		/**
		 * A followed stream that receives nothing from the executor for this long ends cleanly (the client is expected to reconnect).
		 * Keep it below the idle timeouts of the gateway (300s) and the ingress in front of ICIP.
		 */
		private Duration idleTimeout = Duration.ofSeconds(120);

		/** Hard cap on one followed stream; it ends cleanly at this age and the client reconnects. */
		private Duration maxDuration = Duration.ofMinutes(30);

		/**
		 * Concurrent streams one user may hold on this instance; over it the next request gets 429. Unlimited by
		 * default, so a viewer is never refused. Set {@code essedum.training.log-stream.max-per-user} to cap it.
		 */
		private int maxPerUser = Integer.MAX_VALUE;

		/**
		 * Concurrent streams across all users on this instance; over it the next request gets 429. Unlimited by
		 * default. Each open stream holds one request thread (and an idle one ends after {@link #idleTimeout}), so
		 * set {@code essedum.training.log-stream.max-total} if the server ever runs short of threads.
		 */
		private int maxTotal = Integer.MAX_VALUE;
	}
}

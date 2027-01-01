package com.lfn.icip.training.util;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.Base64;
import java.util.HexFormat;

/** Shared helpers for the training package: UTC clock, per-run tokens, hashing. */
public final class TrainingUtil {

	private static final SecureRandom RANDOM = new SecureRandom();

	private TrainingUtil() {
	}

	/** All training timestamps are stored in UTC. */
	public static LocalDateTime now() {
		return LocalDateTime.now(ZoneOffset.UTC);
	}

	/** Random 256-bit per-run callback token (URL-safe base64). Never logged or persisted in clear. */
	public static String newRunToken() {
		byte[] bytes = new byte[32];
		RANDOM.nextBytes(bytes);
		return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
	}

	/** SHA-256 hex digest, used to store per-run tokens hashed. */
	public static String sha256Hex(String value) {
		try {
			MessageDigest digest = MessageDigest.getInstance("SHA-256");
			return HexFormat.of().formatHex(digest.digest(value.getBytes(StandardCharsets.UTF_8)));
		} catch (NoSuchAlgorithmException e) {
			throw new IllegalStateException("SHA-256 not available", e);
		}
	}

	/** Parses an ISO-8601 instant (UTC). Falls back to now() when absent or malformed. */
	public static LocalDateTime parseTs(String value) {
		if (value == null || value.isBlank()) {
			return now();
		}
		try {
			return LocalDateTime.ofInstant(java.time.Instant.parse(value), ZoneOffset.UTC);
		} catch (RuntimeException e) {
			return now();
		}
	}

	/** Constant-time comparison of two hex digests. */
	public static boolean constantTimeEquals(String a, String b) {
		if (a == null || b == null) {
			return false;
		}
		return MessageDigest.isEqual(a.getBytes(StandardCharsets.UTF_8), b.getBytes(StandardCharsets.UTF_8));
	}
}

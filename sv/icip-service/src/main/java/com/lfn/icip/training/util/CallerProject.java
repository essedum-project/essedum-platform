package com.lfn.icip.training.util;

import org.springframework.stereotype.Component;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

import com.lfn.icip.training.exception.TrainingException.ValidationException;

/**
 * The project the caller is working in. The UI sends it as the {@code Project} header on every request (ICIP
 * convention), so every training read and write is scoped to it here rather than trusting a query parameter.
 */
@Component
public class CallerProject {

	public static final String HEADER = "Project";

	/** The caller's project id. 400 when the header is missing or not a number. */
	public long require() {
		String raw = header();
		if (raw == null || raw.isBlank()) {
			throw ValidationException.field(HEADER, "Project header is required");
		}
		try {
			return Long.parseLong(raw.trim());
		} catch (NumberFormatException e) {
			throw ValidationException.field(HEADER, "Project header must be a number");
		}
	}

	/** Returns the caller's project after checking an explicit projectId (query or body) is the same project. */
	public long require(Long requested) {
		long caller = require();
		if (requested != null && requested != caller) {
			throw ValidationException.field("projectId", "does not match the Project header");
		}
		return caller;
	}

	private static String header() {
		if (RequestContextHolder.getRequestAttributes() instanceof ServletRequestAttributes attrs) {
			return attrs.getRequest().getHeader(HEADER);
		}
		return null;
	}
}

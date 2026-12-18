package com.lfn.icip.training.service;

import java.util.LinkedHashMap;
import java.util.Map;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.lfn.icip.training.model.enums.RunState;

/** Shared projections of a run for the UI: state vocabulary and the JSON columns the UI reads as objects. */
public final class RunViews {

	private RunViews() {
	}

	/**
	 * The state the UI knows. The UI has no EVALUATING state (it would render as "Pending"), and an evaluating run is
	 * still running on its target, so it is shown as RUNNING.
	 */
	public static String uiState(RunState state) {
		if (state == null) {
			return null;
		}
		return state == RunState.EVALUATING ? RunState.RUNNING.name() : state.name();
	}

	/** A stored JSON object as a map. Unreadable or missing values give an empty map. */
	public static Map<String, Object> object(ObjectMapper mapper, String raw) {
		if (raw == null || raw.isBlank()) {
			return new LinkedHashMap<>();
		}
		try {
			Map<String, Object> map = mapper.readValue(raw, new TypeReference<Map<String, Object>>() {
			});
			return map == null ? new LinkedHashMap<>() : map;
		} catch (Exception e) {
			return new LinkedHashMap<>();
		}
	}
}

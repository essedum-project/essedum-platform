package com.lfn.icip.training.rest;

import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import com.lfn.icip.training.dto.TrainingDtos.EventAck;
import com.lfn.icip.training.dto.TrainingDtos.EventEnvelope;
import com.lfn.icip.training.event.RunEventIngestor;

import lombok.RequiredArgsConstructor;

/**
 * Executor / SDK -> ICIP. Not reachable by browsers (not in open-paths, excluded at the gateway) and not authenticated
 * by user JWT: the per-run token in X-Run-Token is the credential (MTaaS 2.2, 2.3, 5.3).
 */
@RestController
@RequiredArgsConstructor
@RequestMapping("/${icip.pathPrefix}/training/internal")
public class TrainingInternalController {

	private final RunEventIngestor ingestor;

	@PostMapping("/runs/{runId}/events")
	public ResponseEntity<EventAck> events(@PathVariable String runId,
			@RequestHeader(value = "X-Run-Token", required = false) String token,
			@RequestBody EventEnvelope envelope) {
		return ResponseEntity.ok(ingestor.ingest(runId, token, envelope));
	}
}

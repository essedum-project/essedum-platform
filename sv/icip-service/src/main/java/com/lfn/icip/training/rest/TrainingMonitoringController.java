package com.lfn.icip.training.rest;

import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import com.lfn.icip.training.dto.TrainingDtos.ActionResponse;
import com.lfn.icip.training.dto.TrainingDtos.CheckpointsResponse;
import com.lfn.icip.training.dto.TrainingDtos.EventsResponse;
import com.lfn.icip.training.dto.TrainingDtos.MetricSeries;
import com.lfn.icip.training.dto.TrainingDtos.ResumeRequest;
import com.lfn.icip.training.dto.TrainingDtos.RunDetail;
import com.lfn.icip.training.service.MonitoringQueryService;
import com.lfn.icip.training.service.TrainingRunService;
import com.lfn.icip.training.util.CallerProject;

import lombok.RequiredArgsConstructor;

/**
 * FE-facing monitoring / deployment facade (MTaaS 4.13). deploymentId == run UUID. Each call is scoped to the
 * caller's project, as on the run APIs.
 */
@RestController
@RequiredArgsConstructor
@RequestMapping("/${icip.pathPrefix}/training/deployments/{id}")
public class TrainingMonitoringController {

	private final MonitoringQueryService monitoring;
	private final TrainingRunService runs;
	private final CallerProject caller;

	@GetMapping
	public RunDetail detail(@PathVariable String id) {
		own(id);
		return monitoring.detail(id);
	}

	@GetMapping("/events")
	public EventsResponse events(@PathVariable String id, @RequestParam(defaultValue = "0") long afterSequence,
			@RequestParam(defaultValue = "200") int limit) {
		own(id);
		return monitoring.events(id, afterSequence, limit);
	}

	@GetMapping("/metrics")
	public MetricSeries metrics(@PathVariable String id, @RequestParam(required = false) String name) {
		own(id);
		return monitoring.metric(id, name);
	}

	@GetMapping("/checkpoints")
	public CheckpointsResponse checkpoints(@PathVariable String id) {
		own(id);
		return monitoring.checkpoints(id);
	}

	@PostMapping("/stop")
	public ResponseEntity<ActionResponse> stop(@PathVariable String id,
			@RequestHeader(value = "Idempotency-Key", required = false) String idempotencyKey) {
		own(id);
		return ResponseEntity.accepted().body(monitoring.stop(id, idempotencyKey));
	}

	@PostMapping("/resume")
	public ResponseEntity<ActionResponse> resume(@PathVariable String id, @RequestBody(required = false) ResumeRequest body,
			@RequestHeader(value = "Idempotency-Key", required = false) String idempotencyKey) {
		own(id);
		return ResponseEntity.accepted().body(monitoring.resume(id, body, idempotencyKey));
	}

	@PostMapping("/registration/retry")
	public ResponseEntity<ActionResponse> retryRegistration(@PathVariable String id,
			@RequestHeader(value = "Idempotency-Key", required = false) String idempotencyKey) {
		own(id);
		return ResponseEntity.accepted().body(monitoring.registrationRetry(id, idempotencyKey));
	}

	/** 404 unless the run belongs to the caller's project. */
	private void own(String runId) {
		runs.assertOwned(runId, caller.require());
	}
}

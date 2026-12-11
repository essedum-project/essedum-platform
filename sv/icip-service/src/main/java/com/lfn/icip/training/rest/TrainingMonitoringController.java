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

import lombok.RequiredArgsConstructor;

/** FE-facing monitoring / deployment facade (MTaaS 4.13). deploymentId == run UUID. */
@RestController
@RequiredArgsConstructor
@RequestMapping("/${icip.pathPrefix}/training/deployments/{id}")
public class TrainingMonitoringController {

	private final MonitoringQueryService monitoring;

	@GetMapping
	public RunDetail detail(@PathVariable String id) {
		return monitoring.detail(id);
	}

	@GetMapping("/events")
	public EventsResponse events(@PathVariable String id, @RequestParam(defaultValue = "0") long afterSequence,
			@RequestParam(defaultValue = "200") int limit) {
		return monitoring.events(id, afterSequence, limit);
	}

	@GetMapping("/metrics")
	public MetricSeries metrics(@PathVariable String id, @RequestParam(required = false) String name) {
		return monitoring.metric(id, name);
	}

	@GetMapping("/checkpoints")
	public CheckpointsResponse checkpoints(@PathVariable String id) {
		return monitoring.checkpoints(id);
	}

	@PostMapping("/stop")
	public ResponseEntity<ActionResponse> stop(@PathVariable String id,
			@RequestHeader(value = "Idempotency-Key", required = false) String idempotencyKey) {
		return ResponseEntity.accepted().body(monitoring.stop(id, idempotencyKey));
	}

	@PostMapping("/resume")
	public ResponseEntity<ActionResponse> resume(@PathVariable String id, @RequestBody(required = false) ResumeRequest body,
			@RequestHeader(value = "Idempotency-Key", required = false) String idempotencyKey) {
		return ResponseEntity.accepted().body(monitoring.resume(id, body, idempotencyKey));
	}

	@PostMapping("/registration/retry")
	public ResponseEntity<ActionResponse> retryRegistration(@PathVariable String id,
			@RequestHeader(value = "Idempotency-Key", required = false) String idempotencyKey) {
		return ResponseEntity.accepted().body(monitoring.registrationRetry(id, idempotencyKey));
	}
}

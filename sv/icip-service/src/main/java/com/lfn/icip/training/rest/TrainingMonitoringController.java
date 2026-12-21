package com.lfn.icip.training.rest;

import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import com.lfn.icip.training.dto.DeploymentDtos.DeploymentCheckpoints;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentEvents;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentMetricSeries;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentOperation;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentResumeRequest;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentStatus;
import com.lfn.icip.training.exception.TrainingException.ForbiddenException;
import com.lfn.icip.training.exception.TrainingException.ResourceNotFoundException;
import com.lfn.icip.training.model.TrainingRun;
import com.lfn.icip.training.service.ContainerDeploymentMonitor;
import com.lfn.icip.training.service.DeploymentMonitorService;
import com.lfn.icip.training.service.TrainingRunService;
import com.lfn.icip.training.util.CallerProject;

import lombok.RequiredArgsConstructor;

/**
 * Deployment monitor (MTaaS 4.13), for the front end's deployment-monitor models. deploymentId is the run UUID.
 * A deployment that exists but belongs to another project returns 403 (the monitor shows "access denied");
 * an unknown id returns 404.
 */
@RestController
@RequiredArgsConstructor
@RequestMapping("/${icip.pathPrefix}/training/deployments/{id}")
public class TrainingMonitoringController {

	private final DeploymentMonitorService monitor;
	private final TrainingRunService runs;
	private final CallerProject caller;
	private final ContainerDeploymentMonitor containers;

	@GetMapping
	public DeploymentStatus status(@PathVariable String id,
			@RequestParam(value = "org", required = false) String org) {
		if (!own(id)) {
			return containers.status(id, org);
		}
		return monitor.status(id);
	}

	@GetMapping("/events")
	public DeploymentEvents events(@PathVariable String id, @RequestParam(defaultValue = "0") long afterSequence,
			@RequestParam(defaultValue = "50") int limit) {
		if (!own(id)) {
			return containers.events(id, afterSequence);
		}
		return monitor.events(id, afterSequence, limit);
	}

	@GetMapping("/metrics")
	public DeploymentMetricSeries metrics(@PathVariable String id, @RequestParam(required = false) String name) {
		if (!own(id)) {
			return containers.metrics(id, name);
		}
		return monitor.metrics(id, name);
	}

	@GetMapping("/checkpoints")
	public DeploymentCheckpoints checkpoints(@PathVariable String id) {
		if (!own(id)) {
			return containers.checkpoints(id);
		}
		return monitor.checkpoints(id);
	}

	@PostMapping("/stop")
	public ResponseEntity<DeploymentOperation> stop(@PathVariable String id,
			@RequestHeader(value = "Idempotency-Key", required = false) String idempotencyKey) {
		if (!own(id)) {
			return ResponseEntity.accepted().body(containers.stop(id));
		}
		return ResponseEntity.accepted().body(monitor.stop(id, idempotencyKey));
	}

	@PostMapping("/resume")
	public ResponseEntity<DeploymentOperation> resume(@PathVariable String id,
			@RequestBody(required = false) DeploymentResumeRequest body,
			@RequestHeader(value = "Idempotency-Key", required = false) String idempotencyKey) {
		if (!own(id)) {
			return ResponseEntity.accepted().body(containers.resume(id));
		}
		return ResponseEntity.accepted().body(monitor.resume(id, body, idempotencyKey));
	}

	@PostMapping("/registration/retry")
	public ResponseEntity<DeploymentOperation> retryRegistration(@PathVariable String id,
			@RequestHeader(value = "Idempotency-Key", required = false) String idempotencyKey) {
		if (!own(id)) {
			throw new ResourceNotFoundException("Run not found");
		}
		return ResponseEntity.accepted().body(monitor.retryRegistration(id, idempotencyKey));
	}

	/**
	 * False when no run has this id (the read endpoints then try a container deployment of that name);
	 * 403 if the run belongs to another project.
	 */
	private boolean own(String deploymentId) {
		TrainingRun run;
		try {
			run = runs.findByUuid(deploymentId);
		} catch (ResourceNotFoundException e) {
			return false;
		}
		if (!Long.valueOf(caller.require()).equals(run.getProjectId())) {
			throw new ForbiddenException("You do not have permission to view this deployment");
		}
		return true;
	}
}

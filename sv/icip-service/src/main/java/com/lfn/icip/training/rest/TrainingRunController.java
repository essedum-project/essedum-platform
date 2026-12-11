package com.lfn.icip.training.rest;

import java.util.List;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.domain.Page;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import com.lfn.icip.training.dto.TrainingDtos.ActionResponse;
import com.lfn.icip.training.dto.TrainingDtos.CheckpointView;
import com.lfn.icip.training.dto.TrainingDtos.CheckpointsResponse;
import com.lfn.icip.training.dto.TrainingDtos.LogsResponse;
import com.lfn.icip.training.dto.TrainingDtos.MetricSeries;
import com.lfn.icip.training.dto.TrainingDtos.RegistrationView;
import com.lfn.icip.training.dto.TrainingDtos.ResumeRequest;
import com.lfn.icip.training.dto.TrainingDtos.RunDetail;
import com.lfn.icip.training.dto.TrainingDtos.RunSummary;
import com.lfn.icip.training.dto.TrainingDtos.SubmitRunRequest;
import com.lfn.icip.training.dto.TrainingDtos.SubmitRunResponse;
import com.lfn.icip.training.lineage.LineageService;
import com.lfn.icip.training.exception.TrainingException.ValidationException;
import com.lfn.icip.training.model.enums.LineageKind;
import com.lfn.icip.training.model.enums.RunState;
import com.lfn.icip.training.service.MonitoringQueryService;
import com.lfn.icip.training.service.PromotionService;
import com.lfn.icip.training.service.TrainingRunService;
import com.lfn.ai.comm.lib.util.ICIPUtils;

import lombok.RequiredArgsConstructor;

/** Run APIs (MTaaS 4.3): submit, list, detail, stop, resume, logs, metrics, checkpoints, promote, lineage. */
@RestController
@RequiredArgsConstructor
@RequestMapping("/${icip.pathPrefix}/training")
public class TrainingRunController {

	private final TrainingRunService runs;
	private final MonitoringQueryService monitoring;
	private final PromotionService promotion;
	private final LineageService lineage;

	@Value("${security.claim:#{null}}")
	private String claim;

	@PostMapping("/runs")
	public ResponseEntity<SubmitRunResponse> submit(@RequestBody SubmitRunRequest request) {
		return ResponseEntity.status(HttpStatus.ACCEPTED).body(runs.submit(request, user()));
	}

	@GetMapping("/runs")
	public Page<RunSummary> list(@RequestParam Long projectId, @RequestParam(required = false) RunState state,
			@RequestParam(defaultValue = "0") int page, @RequestParam(defaultValue = "20") int size) {
		return runs.list(projectId, state, page, size);
	}

	@GetMapping("/runs/{runId}")
	public RunDetail get(@PathVariable String runId) {
		return monitoring.detail(runId);
	}

	@PostMapping("/runs/{runId}/stop")
	public ResponseEntity<ActionResponse> stop(@PathVariable String runId,
			@RequestHeader(value = "Idempotency-Key", required = false) String idempotencyKey) {
		return ResponseEntity.accepted().body(runs.stop(runId, idempotencyKey));
	}

	@PostMapping("/runs/{runId}/resume")
	public ResponseEntity<ActionResponse> resume(@PathVariable String runId, @RequestBody(required = false) ResumeRequest request,
			@RequestHeader(value = "Idempotency-Key", required = false) String idempotencyKey) {
		return ResponseEntity.accepted().body(runs.resume(runId, request, idempotencyKey));
	}

	/** Proxied from the executor; logs are never stored. {@code step} and {@code follow} are accepted for contract parity. */
	@GetMapping("/runs/{runId}/logs")
	public LogsResponse logs(@PathVariable String runId, @RequestParam(required = false) Integer attempt,
			@RequestParam(required = false) String step, @RequestParam(defaultValue = "false") boolean follow) {
		return runs.logs(runId, attempt);
	}

	@GetMapping("/runs/{runId}/metrics")
	public List<MetricSeries> metrics(@PathVariable String runId, @RequestParam(required = false) List<String> names,
			@RequestParam(defaultValue = "0") long fromStep) {
		return runs.metrics(runId, names, fromStep);
	}

	@GetMapping("/runs/{runId}/checkpoints")
	public CheckpointsResponse checkpoints(@PathVariable String runId) {
		return runs.checkpoints(runId);
	}

	@PostMapping("/runs/{runId}/checkpoints/{checkpointId}/best")
	public CheckpointView best(@PathVariable String runId, @PathVariable Long checkpointId) {
		return runs.markBest(runId, checkpointId);
	}

	@PostMapping("/runs/{runId}/promote")
	public RegistrationView promote(@PathVariable String runId) {
		return promotion.promote(runId);
	}

	/** Lineage subgraph; direction is DOWNSTREAM (default) or UPSTREAM; depth defaults to 3, max 6. */
	@GetMapping("/lineage/{kind}/{ref}")
	public LineageService.LineageView lineage(@PathVariable String kind, @PathVariable String ref,
			@RequestParam(defaultValue = "DOWNSTREAM") String direction, @RequestParam(required = false) Integer depth) {
		LineageKind parsed;
		try {
			parsed = LineageKind.valueOf(kind.trim().toUpperCase());
		} catch (IllegalArgumentException e) {
			throw new ValidationException("Unknown lineage kind: " + kind);
		}
		return lineage.query(parsed, ref, direction, depth);
	}

	private String user() {
		String u = ICIPUtils.getUser(claim);
		return u == null ? "anonymous" : u;
	}
}

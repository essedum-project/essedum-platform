package com.lfn.icip.training.rest;

import java.util.List;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.domain.Page;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import com.lfn.icip.training.dto.TrainingDtos.ActionResponse;
import com.lfn.icip.training.dto.TrainingDtos.ApproveRequest;
import com.lfn.icip.training.dto.TrainingDtos.CheckpointView;
import com.lfn.icip.training.dto.TrainingDtos.CheckpointsResponse;
import com.lfn.icip.training.dto.TrainingDtos.DatasetRef;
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
import com.lfn.icip.training.util.CallerProject;
import com.lfn.icip.training.util.LogStreamLimiter;
import com.lfn.icip.training.util.TrainingPermissions;
import com.lfn.ai.comm.lib.util.ICIPUtils;

import jakarta.servlet.http.HttpServletResponse;
import lombok.RequiredArgsConstructor;

/**
 * Run APIs (MTaaS 4.3): submit, list, detail, stop, resume, logs, metrics, checkpoints, promote, lineage.
 * Every run-scoped call first checks that the run belongs to the caller's project (the Project header); a run from
 * another project is reported as not found.
 */
@RestController
@RequiredArgsConstructor
@RequestMapping("/${icip.pathPrefix}/training")
public class TrainingRunController {

	private final TrainingRunService runs;
	private final MonitoringQueryService monitoring;
	private final PromotionService promotion;
	private final LineageService lineage;
	private final CallerProject caller;
	private final TrainingPermissions permissions;
	private final LogStreamLimiter logStreamLimiter;
	private final LogStreamResponder logStreamResponder;

	@Value("${security.claim:#{null}}")
	private String claim;

	/** Submit. The Idempotency-Key header makes a retry replay the first response instead of creating a second run. */
	@PostMapping("/runs")
	public ResponseEntity<SubmitRunResponse> submit(@RequestBody SubmitRunRequest request,
			@RequestHeader(value = "Idempotency-Key", required = false) String idempotencyKey) {
		long project = caller.require(request.projectId());
		permissions.require(TrainingPermissions.RUN);
		SubmitRunRequest scoped = withProject(request, project);
		return ResponseEntity.status(HttpStatus.ACCEPTED).body(runs.submitIdempotent(scoped, user(), idempotencyKey));
	}

	/**
	 * Runs of the caller's project, newest first. Optional state, templateId and targetId filters. With targetId, the
	 * totalElements of a state filter is the exact count for that runtime.
	 */
	@GetMapping("/runs")
	public Page<RunSummary> list(@RequestParam(required = false) Long projectId, @RequestParam(required = false) RunState state,
			@RequestParam(required = false) Long templateId, @RequestParam(required = false) Long targetId,
			@RequestParam(required = false) String pipelineName,
			@RequestParam(defaultValue = "0") int page, @RequestParam(defaultValue = "20") int size) {
		return runs.list(caller.require(projectId), state, templateId, targetId, pipelineName, page, size);
	}

	@GetMapping("/runs/{runId}")
	public RunDetail get(@PathVariable String runId) {
		own(runId);
		return monitoring.detail(runId);
	}

	@PostMapping("/runs/{runId}/stop")
	public ResponseEntity<ActionResponse> stop(@PathVariable String runId,
			@RequestHeader(value = "Idempotency-Key", required = false) String idempotencyKey) {
		own(runId);
		return ResponseEntity.accepted().body(runs.stop(runId, idempotencyKey));
	}

	/** Admin approval of a NEEDS_REVIEW run (training:admin). Only that transition is allowed; anything else is 409. */
	@PostMapping("/runs/{runId}/approve")
	public ResponseEntity<ActionResponse> approve(@PathVariable String runId, @RequestBody(required = false) ApproveRequest request,
			@RequestHeader(value = "Idempotency-Key", required = false) String idempotencyKey) {
		own(runId);
		return ResponseEntity.ok(runs.approve(runId, request == null ? null : request.reason(), user(), idempotencyKey));
	}

	@PostMapping("/runs/{runId}/resume")
	public ResponseEntity<ActionResponse> resume(@PathVariable String runId, @RequestBody(required = false) ResumeRequest request,
			@RequestHeader(value = "Idempotency-Key", required = false) String idempotencyKey) {
		own(runId);
		return ResponseEntity.accepted().body(runs.resume(runId, request, idempotencyKey));
	}

	/** Proxied from the executor; logs are never stored. {@code step} and {@code follow} are accepted for contract parity. */
	@GetMapping("/runs/{runId}/logs")
	public LogsResponse logs(@PathVariable String runId, @RequestParam(required = false) Integer attempt,
			@RequestParam(required = false) String step, @RequestParam(defaultValue = "false") boolean follow) {
		own(runId);
		return runs.logs(runId, attempt);
	}

	/**
	 * Live log of a run attempt as chunked {@code text/plain} (UTF-8), streamed from the executor and never stored.
	 * {@code attempt} defaults to the latest, {@code tail} (last N lines, default 500) is limited to 1..100000, and
	 * with {@code follow=true} the response stays open and delivers new lines until the container ends, the stream
	 * has been idle for the configured time, or it reaches its maximum age (clients then reconnect).
	 * Errors are the usual problem+json: 404 for an unknown run or when there is no pod yet, 429 when the caller
	 * already holds the maximum number of streams (unlimited by default), 503 when the executor is unreachable.
	 */
	@GetMapping("/runs/{runId}/logs/stream")
	public void streamLogs(@PathVariable String runId, @RequestParam(required = false) Integer attempt,
			@RequestParam(required = false) Integer tail, @RequestParam(defaultValue = "false") boolean follow,
			HttpServletResponse response) {
		own(runId);
		try (LogStreamLimiter.Permit permit = logStreamLimiter.acquire()) {
			logStreamResponder.write(runs.openLogStream(runId, attempt, tail, follow), response);
		}
	}

	@GetMapping("/runs/{runId}/metrics")
	public List<MetricSeries> metrics(@PathVariable String runId, @RequestParam(required = false) List<String> names,
			@RequestParam(defaultValue = "0") long fromStep) {
		own(runId);
		return runs.metrics(runId, names, fromStep);
	}

	@GetMapping("/runs/{runId}/checkpoints")
	public CheckpointsResponse checkpoints(@PathVariable String runId) {
		own(runId);
		return runs.checkpoints(runId);
	}

	@PostMapping("/runs/{runId}/checkpoints/{checkpointId}/best")
	public CheckpointView best(@PathVariable String runId, @PathVariable Long checkpointId) {
		own(runId);
		return runs.markBest(runId, checkpointId);
	}

	@PostMapping("/runs/{runId}/promote")
	public RegistrationView promote(@PathVariable String runId) {
		own(runId);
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

	/** 404 unless the run belongs to the caller's project. */
	private void own(String runId) {
		runs.assertOwned(runId, caller.require());
	}

	private static SubmitRunRequest withProject(SubmitRunRequest r, long projectId) {
		DatasetRef dataset = r.dataset();
		return new SubmitRunRequest(projectId, r.templateId(), r.computeTargetId(), r.datasetId(), r.datasetVersion(),
				r.params(), r.resources(), r.priority(), r.displayName(), dataset, r.templateVersion(), r.organization(),
				r.connectionId(), r.pipelineName(), r.pipeline());
	}

	private String user() {
		String u = ICIPUtils.getUser(claim);
		return u == null ? "anonymous" : u;
	}
}

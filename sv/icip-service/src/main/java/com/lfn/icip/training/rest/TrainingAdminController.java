package com.lfn.icip.training.rest;

import java.util.List;
import java.util.Map;

import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.*;

import com.lfn.icip.training.dto.TrainingDtos.QuotaRequest;
import com.lfn.icip.training.dto.TrainingDtos.QuotaView;
import com.lfn.icip.training.dto.TrainingDtos.TargetRequest;
import com.lfn.icip.training.dto.TrainingDtos.TargetView;
import com.lfn.icip.training.service.ComputeTargetService;
import com.lfn.icip.training.service.QuotaService;
import com.lfn.icip.training.util.CallerProject;

import lombok.RequiredArgsConstructor;

/**
 * Quotas and compute targets (MTaaS 4.5 / 4.6). Writes require training:admin / capacity:admin.
 * The queue view is served by TrainingUserController.
 * The full target view (executor URL) is served on /targets/manage only; the wizard reads /targets (UserViewService).
 */
@RestController
@RequiredArgsConstructor
@RequestMapping("/${icip.pathPrefix}/training")
public class TrainingAdminController {

	private final QuotaService quotas;
	private final ComputeTargetService targets;
	private final CallerProject caller;

	@GetMapping("/quotas")
	public List<QuotaView> quotas(@RequestParam(required = false) Long projectId) {
		return quotas.list(caller.require(projectId));
	}

	@PutMapping("/quotas")
	public QuotaView upsertQuota(@RequestBody QuotaRequest request) {
		return quotas.upsert(request);
	}

	/** Full admin view of every target, including the executor URL. */
	@GetMapping("/targets/manage")
	public List<TargetView> manageTargets() {
		return targets.list();
	}

	@PostMapping("/targets")
	@ResponseStatus(HttpStatus.CREATED)
	public TargetView createTarget(@RequestBody TargetRequest request) {
		return targets.create(request);
	}

	@PutMapping("/targets/{id}")
	public TargetView updateTarget(@PathVariable Long id, @RequestBody TargetRequest request) {
		return targets.update(id, request);
	}

	@PostMapping("/targets/{id}/test")
	public Map<String, Object> testTarget(@PathVariable Long id) {
		return Map.of("targetId", id, "healthy", targets.test(id));
	}
}

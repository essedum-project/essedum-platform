package com.lfn.icip.training.rest;

import java.util.List;
import java.util.Map;

import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.*;

import com.lfn.icip.training.dto.TrainingDtos.QueueEntry;
import com.lfn.icip.training.dto.TrainingDtos.QuotaRequest;
import com.lfn.icip.training.dto.TrainingDtos.QuotaView;
import com.lfn.icip.training.dto.TrainingDtos.TargetRequest;
import com.lfn.icip.training.dto.TrainingDtos.TargetView;
import com.lfn.icip.training.service.ComputeTargetService;
import com.lfn.icip.training.service.QuotaService;
import com.lfn.icip.training.service.TrainingRunService;

import lombok.RequiredArgsConstructor;

/** Quotas, compute targets and queue view (admin, MTaaS 4.5 / 4.6). Writes require training:admin / capacity:admin. */
@RestController
@RequiredArgsConstructor
@RequestMapping("/${icip.pathPrefix}/training")
public class TrainingAdminController {

	private final QuotaService quotas;
	private final ComputeTargetService targets;
	private final TrainingRunService runs;

	@GetMapping("/quotas")
	public List<QuotaView> quotas(@RequestParam Long projectId) {
		return quotas.list(projectId);
	}

	@PutMapping("/quotas")
	public QuotaView upsertQuota(@RequestBody QuotaRequest request) {
		return quotas.upsert(request);
	}

	@GetMapping("/targets")
	public List<TargetView> targets() {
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

	@GetMapping("/queue")
	public List<QueueEntry> queue(@RequestParam Long targetId) {
		return runs.queue(targetId);
	}
}

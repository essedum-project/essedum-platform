package com.lfn.icip.training.rest;

import java.util.List;

import org.springframework.web.bind.annotation.*;

import com.lfn.icip.training.dto.TrainingDtos.ComputeTargetOption;
import com.lfn.icip.training.dto.TrainingDtos.ConnectionOption;
import com.lfn.icip.training.dto.TrainingDtos.DatasetOption;
import com.lfn.icip.training.dto.TrainingDtos.QueueEntry;
import com.lfn.icip.training.dto.TrainingDtos.QuotaCapacityView;
import com.lfn.icip.training.dto.TrainingDtos.TargetHealthView;
import com.lfn.icip.training.executor.ExecutorDtos.ClusterInfo;
import com.lfn.icip.training.service.ComputeTargetService;
import com.lfn.icip.training.service.TrainingRunService;
import com.lfn.icip.training.service.UserViewService;
import com.lfn.icip.training.util.CallerProject;

import lombok.RequiredArgsConstructor;

/**
 * User-facing read APIs for the MTaaS UI (training:run): compute targets for the wizard, datasets, the capacity card,
 * the live queue and per-runtime health. The full target view and quota writes stay on the admin controller.
 */
@RestController
@RequiredArgsConstructor
@RequestMapping("/${icip.pathPrefix}/training")
public class TrainingUserController {

	private final UserViewService views;
	private final ComputeTargetService targets;
	private final TrainingRunService runs;
	private final CallerProject caller;
	private final com.lfn.icip.training.service.TrainingPipelineService pipelines;
	private final com.lfn.icip.training.util.TrainingPermissions permissions;

	@GetMapping("/templates/pipelines")
	public List<com.lfn.icip.training.dto.TrainingDtos.PipelineOption> pipelines(@RequestParam String org) {
		permissions.require(com.lfn.icip.training.util.TrainingPermissions.RUN);
		return pipelines.list(caller.require(), org);
	}

	/** Compute targets for the wizard dropdown. Disabled targets are included with enabled=false. */
	@GetMapping("/targets")
	public List<ComputeTargetOption> targets() {
		return views.computeTargets();
	}

	/** Live cluster/server info of a target (AKS nodes, pools, GPU types), read through the training executor. */
	@GetMapping("/targets/{id}/cluster-info")
	public ClusterInfo clusterInfo(@PathVariable Long id) {
		return views.clusterInfo(id);
	}

	/** Live connectivity of a target, probed through the executor's /health. Read-only; the stored status is not changed. */
	@GetMapping("/targets/{id}/health")
	public TargetHealthView health(@PathVariable Long id) {
		return targets.health(id);
	}

	/**
	 * Active runs on a target (QUEUED, ADMITTED, RUNNING) in admission order. The caller's own rows carry their projectId;
	 * other projects' rows carry null, so the queue shows ordering and load without revealing other projects.
	 */
	@GetMapping("/queue")
	public List<QueueEntry> queue(@RequestParam Long targetId) {
		return runs.queue(targetId, caller.require());
	}

	/** Datasets of an organization for the wizard. The org comes from the page URL, as in the other ICIP dataset APIs. */
	@GetMapping("/datasets")
	public List<DatasetOption> datasets(@RequestParam String org) {
		return views.datasets(org);
	}

	/**
	 * Connections of an organization for the wizard, each with the compute target it selects. No connection details.
	 * Also served under /targets/connections, which the API gateway already routes (it has no /training/connections route).
	 */
	@GetMapping({ "/connections", "/targets/connections" })
	public List<ConnectionOption> connections(@RequestParam String org) {
		return views.connections(org);
	}

	@GetMapping("/quota-capacity")
	public QuotaCapacityView quotaCapacity(@RequestParam(required = false) Long projectId) {
		return views.quotaCapacity(caller.require(projectId));
	}
}

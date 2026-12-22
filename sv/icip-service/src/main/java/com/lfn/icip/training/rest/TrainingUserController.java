package com.lfn.icip.training.rest;

import java.util.List;

import org.springframework.web.bind.annotation.*;

import com.lfn.icip.training.dto.TrainingDtos.ComputeTargetOption;
import com.lfn.icip.training.dto.TrainingDtos.ConnectionOption;
import com.lfn.icip.training.dto.TrainingDtos.DatasetOption;
import com.lfn.icip.training.dto.TrainingDtos.QuotaCapacityView;
import com.lfn.icip.training.executor.ExecutorDtos.ClusterInfo;
import com.lfn.icip.training.service.UserViewService;
import com.lfn.icip.training.util.CallerProject;

import lombok.RequiredArgsConstructor;

/**
 * User-facing read APIs for the MTaaS UI (training:run): compute targets for the wizard, datasets, and the capacity card.
 * The admin reads (full target view, quotas, queue) stay on the admin controller.
 */
@RestController
@RequiredArgsConstructor
@RequestMapping("/${icip.pathPrefix}/training")
public class TrainingUserController {

	private final UserViewService views;
	private final CallerProject caller;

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

	/** Datasets of an organization for the wizard. The org comes from the page URL, as in the other ICIP dataset APIs. */
	@GetMapping("/datasets")
	public List<DatasetOption> datasets(@RequestParam String org) {
		return views.datasets(org);
	}

	/** Connections of an organization for the wizard, each with the compute target it selects. No connection details. */
	@GetMapping("/connections")
	public List<ConnectionOption> connections(@RequestParam String org) {
		return views.connections(org);
	}

	@GetMapping("/quota-capacity")
	public QuotaCapacityView quotaCapacity(@RequestParam(required = false) Long projectId) {
		return views.quotaCapacity(caller.require(projectId));
	}
}

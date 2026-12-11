package com.lfn.icip.training.rest;

import java.util.List;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import com.lfn.icip.training.dto.TrainingDtos.ComputeTargetOption;
import com.lfn.icip.training.dto.TrainingDtos.DatasetOption;
import com.lfn.icip.training.dto.TrainingDtos.QuotaCapacityView;
import com.lfn.icip.training.service.UserViewService;

import lombok.RequiredArgsConstructor;

/**
 * User-facing read APIs used by the run wizard and capacity card (mock screens: mtaas_configuration_submission).
 * The admin equivalents (/training/targets, /training/quotas) stay capacity:admin only.
 */
@RestController
@RequiredArgsConstructor
@RequestMapping("/${icip.pathPrefix}/training")
public class TrainingUserController {

	private final UserViewService views;

	@GetMapping("/compute-targets")
	public List<ComputeTargetOption> computeTargets() {
		return views.computeTargets();
	}

	/** Datasets of an organization for the wizard. The org comes from the page URL, as in the other ICIP dataset APIs. */
	@GetMapping("/datasets")
	public List<DatasetOption> datasets(@RequestParam String org) {
		return views.datasets(org);
	}

	@GetMapping("/quota-capacity")
	public QuotaCapacityView quotaCapacity(@RequestParam Long projectId) {
		return views.quotaCapacity(projectId);
	}
}

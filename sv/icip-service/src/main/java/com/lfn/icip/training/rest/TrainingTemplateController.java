package com.lfn.icip.training.rest;

import java.util.List;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.*;

import com.lfn.icip.training.dto.TrainingDtos.TemplateRequest;
import com.lfn.icip.training.dto.TrainingDtos.TemplateView;
import com.lfn.icip.training.service.TrainingTemplateService;
import com.lfn.icip.training.util.CallerProject;
import com.lfn.ai.comm.lib.util.ICIPUtils;

import lombok.RequiredArgsConstructor;

/**
 * Training templates. Read = training:run, write = training:admin (enforced by the gateway / USM; see docs).
 * Every call is scoped to the caller's project (the Project header). {@code projectId} is optional on reads.
 */
@RestController
@RequiredArgsConstructor
@RequestMapping("/${icip.pathPrefix}/training/templates")
public class TrainingTemplateController {

	private final TrainingTemplateService service;
	private final CallerProject caller;

	@Value("${security.claim:#{null}}")
	private String claim;

	/** Latest version of each template in the caller's project, as a plain array. */
	@GetMapping
	public List<TemplateView> list(@RequestParam(required = false) Long projectId) {
		return service.list(caller.require(projectId));
	}

	@PostMapping
	@ResponseStatus(HttpStatus.CREATED)
	public TemplateView create(@RequestBody TemplateRequest request) {
		long project = caller.require(request.projectId());
		return service.create(withProject(request, project), user());
	}

	@GetMapping("/{id}")
	public TemplateView get(@PathVariable Long id, @RequestParam(required = false) Long projectId) {
		return service.get(id, caller.require(projectId));
	}

	/** Creates the next version; the current version is never mutated. */
	@PutMapping("/{id}")
	@ResponseStatus(HttpStatus.CREATED)
	public TemplateView newVersion(@PathVariable Long id, @RequestBody TemplateRequest request) {
		long project = caller.require(request.projectId());
		return service.newVersion(id, withProject(request, project), user());
	}

	private static TemplateRequest withProject(TemplateRequest r, long projectId) {
		return new TemplateRequest(projectId, r.name(), r.framework(), r.image(), r.entrypoint(), r.paramSchema(),
				r.workflowDef(), r.defaultResources(), r.evalGates(), r.retryPolicy(), r.description(), r.tags());
	}

	private String user() {
		String u = ICIPUtils.getUser(claim);
		return u == null ? "anonymous" : u;
	}
}

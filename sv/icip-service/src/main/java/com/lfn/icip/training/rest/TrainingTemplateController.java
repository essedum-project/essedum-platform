package com.lfn.icip.training.rest;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.PageRequest;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.*;

import com.lfn.icip.training.dto.TrainingDtos.TemplateRequest;
import com.lfn.icip.training.dto.TrainingDtos.TemplateView;
import com.lfn.icip.training.service.TrainingTemplateService;
import com.lfn.icip.training.util.TrainingUtil;
import com.lfn.ai.comm.lib.util.ICIPUtils;

import lombok.RequiredArgsConstructor;

/** Training templates. Read = training:run, write = training:admin (enforced by the gateway / USM; see docs). */
@RestController
@RequiredArgsConstructor
@RequestMapping("/${icip.pathPrefix}/training/templates")
public class TrainingTemplateController {

	private final TrainingTemplateService service;

	@Value("${security.claim:#{null}}")
	private String claim;

	@GetMapping
	public Page<TemplateView> list(@RequestParam Long projectId, @RequestParam(defaultValue = "0") int page,
			@RequestParam(defaultValue = "20") int size) {
		return service.list(projectId, PageRequest.of(Math.max(page, 0), Math.min(Math.max(size, 1), 200)));
	}

	@PostMapping
	@ResponseStatus(HttpStatus.CREATED)
	public TemplateView create(@RequestBody TemplateRequest request) {
		return service.create(request, user());
	}

	@GetMapping("/{id}")
	public TemplateView get(@PathVariable Long id, @RequestParam Long projectId) {
		return service.get(id, projectId);
	}

	/** Creates the next version; the current version is never mutated. */
	@PutMapping("/{id}")
	@ResponseStatus(HttpStatus.CREATED)
	public TemplateView newVersion(@PathVariable Long id, @RequestBody TemplateRequest request) {
		return service.newVersion(id, request, user());
	}

	private String user() {
		String u = ICIPUtils.getUser(claim);
		return u == null ? "anonymous" : u;
	}
}

package com.lfn.icip.training.service;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.springframework.data.domain.Pageable;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.lfn.icip.training.dto.TrainingDtos.TemplateRequest;
import com.lfn.icip.training.dto.TrainingDtos.TemplateView;
import com.lfn.icip.training.exception.TrainingException.ResourceNotFoundException;
import com.lfn.icip.training.exception.TrainingException.ValidationException;
import com.lfn.icip.training.model.TrainingTemplate;
import com.lfn.icip.training.repository.TrainingTemplateRepository;
import com.lfn.icip.training.util.JsonSchemaLite;

import lombok.RequiredArgsConstructor;

/** Templates are versioned: PUT never mutates a published version, it inserts the next one. */
@Service
@RequiredArgsConstructor
public class TrainingTemplateService {

	private final TrainingTemplateRepository repository;
	private final ObjectMapper mapper;

	/** The latest version of each template in the project (the catalog view). Disabled templates are included. */
	@Transactional(readOnly = true)
	public List<TemplateView> list(Long projectId) {
		Map<String, TrainingTemplate> latest = new LinkedHashMap<>();
		// The repository orders by name, then version DESC, so the first row per name is the latest version.
		for (TrainingTemplate t : repository.findByProjectIdOrderByNameAscVersionDesc(projectId, Pageable.unpaged())) {
			latest.putIfAbsent(t.getName(), t);
		}
		List<TemplateView> out = new ArrayList<>();
		latest.values().forEach(t -> out.add(view(t)));
		return out;
	}

	@Transactional(readOnly = true)
	public TemplateView get(Long id, Long projectId) {
		return view(find(id, projectId));
	}

	@Transactional
	public TemplateView create(TemplateRequest req, String user) {
		if (req.projectId() == null) {
			throw ValidationException.field("projectId", "projectId is required");
		}
		TrainingTemplate t = new TrainingTemplate();
		apply(t, req, req.name());
		t.setProjectId(req.projectId());
		t.setVersion(1);
		t.setCreatedBy(user);
		return view(repository.save(t));
	}

	/** Creates the next version of an existing template. The previous version is left untouched. */
	@Transactional
	public TemplateView newVersion(Long id, TemplateRequest req, String user) {
		TrainingTemplate previous = find(id, req.projectId());
		String name = req.name() == null ? previous.getName() : req.name();
		int next = repository.findTopByProjectIdAndNameOrderByVersionDesc(previous.getProjectId(), name)
				.map(t -> t.getVersion() + 1).orElse(1);
		TrainingTemplate t = new TrainingTemplate();
		apply(t, req, name);
		t.setProjectId(previous.getProjectId());
		t.setVersion(next);
		t.setCreatedBy(user);
		return view(repository.save(t));
	}

	private TrainingTemplate find(Long id, Long projectId) {
		TrainingTemplate t = projectId == null
				? repository.findById(id).orElse(null)
				: repository.findByIdAndProjectId(id, projectId).orElse(null);
		if (t == null) {
			throw new ResourceNotFoundException("Template not found");
		}
		return t;
	}

	private void apply(TrainingTemplate t, TemplateRequest req, String name) {
		if (name == null || name.isBlank()) {
			throw ValidationException.field("name", "name is required");
		}
		if (req.framework() == null) {
			throw ValidationException.field("framework", "framework is required");
		}
		if (req.image() == null || req.image().isBlank()) {
			throw ValidationException.field("image", "image is required");
		}
		JsonNode schema = mapper.valueToTree(req.paramSchema() == null ? Map.of("type", "object") : req.paramSchema());
		JsonSchemaLite.validateSchema(schema);
		t.setName(name);
		t.setFramework(req.framework());
		t.setImage(req.image());
		t.setEntrypoint(req.entrypoint());
		t.setParamSchema(json(schema));
		t.setWorkflowDef(json(req.workflowDef() == null ? Map.of() : req.workflowDef()));
		t.setDefaultResources(req.defaultResources() == null ? null : json(req.defaultResources()));
		t.setEvalGates(req.evalGates() == null ? null : json(req.evalGates()));
		t.setRetryPolicy(req.retryPolicy() == null ? null : json(req.retryPolicy()));
		t.setDescription(req.description() == null ? null : truncate(req.description().trim(), 1024));
		t.setTags(json(req.tags() == null ? List.of() : req.tags()));
	}

	TemplateView view(TrainingTemplate t) {
		return new TemplateView(t.getId(), t.getName(), t.getVersion(), t.getFramework(), t.getImage(), t.getEntrypoint(),
				t.getProjectId(), t.getCreatedBy(), t.getCreatedAt(), t.getActive(), t.getDescription(), tagsOf(t.getTags()),
				read(t.getParamSchema()), read(t.getDefaultResources()), read(t.getEvalGates()), read(t.getRetryPolicy()));
	}

	private List<String> tagsOf(String raw) {
		if (raw == null || raw.isBlank()) {
			return List.of();
		}
		try {
			return mapper.readValue(raw, new TypeReference<List<String>>() {
			});
		} catch (Exception e) {
			return List.of();
		}
	}

	private String json(Object value) {
		try {
			return value instanceof JsonNode n ? mapper.writeValueAsString(n) : mapper.writeValueAsString(value);
		} catch (Exception e) {
			throw new ValidationException("Template JSON field is not serialisable");
		}
	}

	private JsonNode read(String raw) {
		try {
			return raw == null ? null : mapper.readTree(raw);
		} catch (Exception e) {
			return null;
		}
	}

	private static String truncate(String s, int max) {
		return s.length() <= max ? s : s.substring(0, max);
	}
}

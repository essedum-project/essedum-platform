package com.lfn.icip.training.service;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.sql.Blob;
import java.sql.SQLException;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.lfn.iamp.usm.repository.ProjectRepository;
import com.lfn.icip.dataset.model.ICIPDataset;
import com.lfn.icip.dataset.service.impl.ICIPDatasetPluginsService;
import com.lfn.icip.dataset.service.util.IICIPDataSetServiceUtil.DATATYPE;
import com.lfn.icip.dataset.service.util.IICIPDataSetServiceUtil.SQLPagination;
import com.lfn.icip.icipwebeditor.model.ICIPStreamingServices;
import com.lfn.icip.icipwebeditor.repository.ICIPStreamingServicesRepository;
import com.lfn.icip.icipwebeditor.service.IICIPAiAgentService;
import com.lfn.icip.icipwebeditor.service.IICIPNativeScriptService;
import com.lfn.icip.training.dto.TrainingDtos.PipelineExecution;
import com.lfn.icip.training.dto.TrainingDtos.PipelineOption;
import com.lfn.icip.training.dto.TrainingDtos.PipelineSnapshot;
import com.lfn.icip.training.exception.TrainingException;
import com.lfn.icip.training.exception.TrainingException.ResourceNotFoundException;
import com.lfn.icip.training.exception.TrainingException.ValidationException;

import lombok.RequiredArgsConstructor;

@Service
@RequiredArgsConstructor
public class TrainingPipelineService {
	private static final Logger log = LoggerFactory.getLogger(TrainingPipelineService.class);
	private final ICIPStreamingServicesRepository pipelines;
	private final IICIPAiAgentService scripts;
	private final IICIPNativeScriptService nativeScripts;
	private final ProjectRepository projects;
	private final ICIPDatasetPluginsService datasets;
	private final TrainingArtifactStore artifacts;
	private final ObjectMapper mapper;
	static final int MAX_CODE_BYTES = 16 * 1024 * 1024;

	@Transactional(readOnly = true)
	public List<PipelineOption> list(long projectId, String org) {
		Map<String, ICIPStreamingServices> selected = new LinkedHashMap<>();
		for (String scopedOrg : scopedOrganizations(projectId, org)) {
			pipelines.findByOrganizationAndDeletedFalseAndType(scopedOrg, "TrainingPipeline").stream()
					.filter(p -> belongs(p, projectId))
					.forEach(p -> selected.putIfAbsent(p.getName(), p));
		}
		return selected.values().stream().map(p -> option(p, p.getOrganization())).toList();
	}

	private List<String> scopedOrganizations(long projectId, String org) {
		if (projectId <= 0 || projectId > Integer.MAX_VALUE) {
			throw ValidationException.field("projectId", "Invalid project id");
		}
		var project = projects.findById(Math.toIntExact(projectId))
				.orElseThrow(() -> new ResourceNotFoundException("Project not found"));
		// The shell stores the portfolio name as the organization; older sessions use the project name.
		String portfolio = project.getPortfolioId() == null ? null : project.getPortfolioId().getPortfolioName();
		if (org == null || org.isBlank() || !(org.equals(project.getName()) || org.equals(portfolio))) {
			throw ValidationException.field("organization",
					"Organization must match the selected project's name or its portfolio");
		}
		// New pipelines use the project name; legacy pipelines use its portfolio.
		// Prefer the project-scoped pipeline when both have the same name.
		return portfolio == null || portfolio.isBlank() || portfolio.equals(project.getName())
				? List.of(project.getName()) : List.of(project.getName(), portfolio);
	}

	private static boolean belongs(ICIPStreamingServices p, long projectId) {
		return p.getProjectId() == null || p.getProjectId().longValue() == projectId;
	}

	private ICIPStreamingServices require(long projectId, String org, String name) {
		if (name == null || name.isBlank() || name.length() > 128) {
			throw ValidationException.field("pipeline.name", "Select a training pipeline (name up to 128 characters)");
		}
		for (String scopedOrg : scopedOrganizations(projectId, org)) {
			ICIPStreamingServices p = pipelines.findByNameAndOrganization(name, scopedOrg);
			if (p != null && !p.isDeleted() && "TrainingPipeline".equals(p.getType()) && belongs(p, projectId)) {
				return p;
			}
		}
		throw new ResourceNotFoundException("Training pipeline not found in this project");
	}

	private PipelineOption option(ICIPStreamingServices p, String org) {
		List<String> files = savedFiles(p.getName(), org).stream().map(SavedFile::path).sorted().toList();
		try {
			JsonNode settings = mapper.readTree(p.getJsonContent() == null || p.getJsonContent().isBlank() ? "{}" : p.getJsonContent())
					.path("pipeline_attributes");
			// Only execution defaults are exposed, never Git credentials or other pipeline metadata.
			Map<String, Object> defaults = new LinkedHashMap<>();
			for (String key : List.of("dataset", "epochs", "batchSize", "lr", "loraRank", "loraAlpha", "maxLen", "useGpu")) {
				if (settings.hasNonNull(key)) {
					defaults.put(key, mapper.convertValue(settings.get(key), Object.class));
				}
			}
			return new PipelineOption(p.getName(), p.getAlias(), files, defaults);
		} catch (IOException e) {
			throw new ValidationException("Training pipeline " + p.getName() + " has invalid saved configuration");
		}
	}

	private record SavedFile(String path, Blob content) {}

	private List<SavedFile> savedFiles(String name, String org) {
		var nativeFiles = nativeScripts.findByOrgAndName(name, org);
		if (!nativeFiles.isEmpty()) {
			return nativeFiles.stream().map(s -> new SavedFile(path(s.getFilename()), s.getFilescript())).toList();
		}
		return scripts.findByNameAndOrg(name, org).stream()
				.map(s -> new SavedFile(path(s.getFilePath() == null || s.getFilePath().isBlank()
						? s.getFilename() : s.getFilePath()), s.getFilescript())).toList();
	}

	public PipelineSnapshot snapshot(long projectId, String org, String runId, PipelineExecution execution,
			ICIPDataset dataset) {
		ICIPStreamingServices pipeline = require(projectId, org, execution.name());
		if (!List.of("SCRIPT", "SDK").contains(execution.mode() == null ? "" : execution.mode())) {
			throw ValidationException.field("pipeline.mode", "Choose SCRIPT or SDK");
		}
		String entry = execution.entrypoint();
		String[] parts = entry == null ? new String[0] : entry.split(":", -1);
		if (parts.length != ("SDK".equals(execution.mode()) ? 2 : 1)
				|| (parts.length == 2 && !parts[1].matches("[A-Za-z_][A-Za-z0-9_]*"))) {
			throw ValidationException.field("pipeline.entrypoint", "Use path/to/train.py, or path/to/train.py:function for SDK mode");
		}
		String entryFile = path(parts[0]);
		if (!entryFile.endsWith(".py")) {
			throw ValidationException.field("pipeline.entrypoint", "Select a Python (.py) file");
		}
		Map<String, byte[]> files = new LinkedHashMap<>();
		int size = 0;
		try {
			for (var script : savedFiles(execution.name(), pipeline.getOrganization())) {
				String file = script.path();
				if (script.content() == null) {
					throw ValidationException.field("pipeline",
							"Saved file " + file + " has no stored code; save its content to the pipeline file store before running");
				}
				if (script.content().length() > MAX_CODE_BYTES
						|| files.size() >= 1000) {
					throw ValidationException.field("pipeline", "Pipeline snapshot supports up to 1000 files and 16 MiB of code");
				}
				int length = Math.toIntExact(script.content().length());
				byte[] content = length == 0 ? new byte[0] : script.content().getBytes(1, length);
				size += content.length;
				if (size > MAX_CODE_BYTES || files.putIfAbsent("code/" + file, content) != null) {
					throw ValidationException.field("pipeline", "Pipeline exceeds 16 MiB or contains duplicate file paths");
				}
			}
		} catch (SQLException e) {
			log.error("Cannot read saved training pipeline files", e);
			throw new TrainingException(HttpStatus.SERVICE_UNAVAILABLE, "PIPELINE_UNAVAILABLE",
					"Cannot read the pipeline's saved files", true);
		}
		if (!files.containsKey("code/" + entryFile)) {
			throw ValidationException.field("pipeline.entrypoint", "Entrypoint is not a saved pipeline file; save it first");
		}
		String datasetFile = "data.json";
		byte[] data;
		if (execution.datasetUri() != null && !execution.datasetUri().isBlank()) {
			String uri = execution.datasetUri().trim();
			data = artifacts.readDataset(uri, projectId);
			String key = java.net.URI.create(uri).getPath();
			datasetFile = path(key.substring(key.lastIndexOf('/') + 1));
		} else {
			StagedDataset staged = stageSelectedDataset(dataset);
			data = staged.content();
			datasetFile = staged.fileName();
		}
		files.put("inputs/" + datasetFile, data);
		String root = artifacts.root(projectId, runId);
		artifacts.write(root, files);
		return new PipelineSnapshot(execution.name(), entryFile + (parts.length == 2 ? ":" + parts[1] : ""),
				execution.mode(), root + "code/", root + "inputs/", datasetFile);
	}

	private record StagedDataset(String fileName, byte[] content) {}

	/**
	 * Stages the run's selected dataset without an explicit URI: file-backed datasets (an object in S3/MinIO storage)
	 * are copied as their original file, every other connector is exported as data.json.
	 */
	private StagedDataset stageSelectedDataset(ICIPDataset dataset) {
		String objectName = datasetObjectName(dataset);
		if (objectName != null) {
			try {
				byte[] raw = datasets.getDataSetService(dataset).getFileDataAsBytes(dataset, objectName);
				if (raw != null && raw.length > TrainingArtifactStore.MAX_DATA_BYTES) {
					throw ValidationException.field("dataset.id", "Dataset file exceeds the 64 MiB training snapshot limit");
				}
				if (raw != null && raw.length > 0) {
					return new StagedDataset(safeFileName(objectName), raw);
				}
			} catch (ValidationException e) {
				throw e;
			} catch (RuntimeException e) {
				log.warn("Cannot read dataset file {}; exporting the dataset as JSON instead", objectName, e);
			}
		}
		return new StagedDataset("data.json", export(dataset));
	}

	private String datasetObjectName(ICIPDataset dataset) {
		String attributes = dataset.getAttributes();
		if (attributes == null || attributes.isBlank()) {
			return null;
		}
		try {
			String object = mapper.readTree(attributes).path("object").asText("").trim();
			return object.isEmpty() || object.endsWith("/") ? null : object;
		} catch (IOException e) {
			return null;
		}
	}

	static String safeFileName(String objectName) {
		String name = objectName.substring(objectName.lastIndexOf('/') + 1).replaceAll("[^A-Za-z0-9._-]", "_")
				.replaceAll("^\\.+", "");
		return name.isEmpty() ? "data" : name;
	}

	private byte[] export(ICIPDataset dataset) {
		try {
			String exported = datasets.getDataSetService(dataset)
					.getDatasetData(dataset, new SQLPagination(0, -1, null, 0), DATATYPE.ALL, String.class);
			if (exported == null || exported.getBytes(StandardCharsets.UTF_8).length > TrainingArtifactStore.MAX_DATA_BYTES) {
				throw ValidationException.field("dataset.id", "Dataset cannot be exported or exceeds the 64 MiB training snapshot limit");
			}
			JsonNode data = mapper.readTree(exported);
			if (data == null || !data.isArray() || data.isEmpty()) {
				throw ValidationException.field("dataset.id",
						"The selected dataset has no rows to train on. Pick a dataset that returns data");
			}
			return mapper.writeValueAsBytes(data);
		} catch (SQLException | IOException e) {
			log.error("Cannot export selected training dataset", e);
			throw ValidationException.field("dataset.id",
					"Cannot read the selected dataset; check its connection and try again");
		}
	}

	static String path(String value) {
		if (value == null || value.isBlank() || value.startsWith("/") || value.contains("\\")
				|| value.contains("\u0000") || value.contains(":")
				|| java.util.Arrays.stream(value.split("/", -1)).anyMatch(p -> p.isEmpty() || p.equals(".") || p.equals(".."))) {
			throw ValidationException.field("pipeline.entrypoint", "Use a relative path without empty, '.' or '..' segments");
		}
		return value;
	}
}

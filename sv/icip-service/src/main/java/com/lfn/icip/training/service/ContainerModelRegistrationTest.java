package com.lfn.icip.training.service;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.List;

import org.junit.jupiter.api.Test;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.lfn.icip.icipwebeditor.model.dto.ICIPMLFederatedModelDTO;

/** The model a container deployment is registered as: which version the monitor reports, its name and its path. */
class ContainerModelRegistrationTest {

	private final ContainerDeploymentMonitor monitor = new ContainerDeploymentMonitor();
	private static final ObjectMapper MAPPER = new ObjectMapper();

	private static ICIPMLFederatedModelDTO model(int id, String name, String version) {
		ICIPMLFederatedModelDTO m = new ICIPMLFederatedModelDTO();
		m.setId(id);
		m.setName(name);
		m.setVersion(version);
		return m;
	}

	@Test
	void noModelMeansNothingRegistered() {
		assertThat(ContainerDeploymentMonitor.latestVersion(null)).isNull();
		assertThat(ContainerDeploymentMonitor.latestVersion(List.of())).isNull();
	}

	@Test
	void theNewestVersionIsReportedByNumberNotByText() {
		List<ICIPMLFederatedModelDTO> versions = List.of(model(1, "data-feature", "v9"), model(2, "data-feature", "v10"),
				model(3, "data-feature", "v2"));

		assertThat(ContainerDeploymentMonitor.latestVersion(versions).getVersion()).isEqualTo("v10");
	}

	@Test
	void versionsWithoutNumbersFallBackToTheNewestRow() {
		List<ICIPMLFederatedModelDTO> versions = List.of(model(4, "m", null), model(7, "m", "latest"), model(5, "m", ""));

		assertThat(ContainerDeploymentMonitor.latestVersion(versions).getId()).isEqualTo(7);
	}

	@Test
	void theNameCarriesTheVersionWithoutDoublingTheV() {
		assertThat(ContainerDeploymentMonitor.displayName(model(1, "data-feature", "1"))).isEqualTo("data-feature v1");
		assertThat(ContainerDeploymentMonitor.displayName(model(1, "data-feature", "v2"))).isEqualTo("data-feature v2");
		assertThat(ContainerDeploymentMonitor.displayName(model(1, "data-feature", "V3"))).isEqualTo("data-feature v3");
	}

	@Test
	void aModelWithoutAVersionShowsJustItsName() {
		assertThat(ContainerDeploymentMonitor.displayName(model(1, "data-feature", null))).isEqualTo("data-feature");
		assertThat(ContainerDeploymentMonitor.displayName(model(1, "data-feature", "  "))).isEqualTo("data-feature");
	}

	@Test
	void aPathNeedsBucketPathAndObject() {
		assertThat(monitor.hasPath(null)).isFalse();
		assertThat(monitor.hasPath("")).isFalse();
		assertThat(monitor.hasPath("not json")).isFalse();
		assertThat(monitor.hasPath("{\"bucket\":\"aiptest\",\"path\":\"ai-pipeline-scripts/x\"}")).isFalse();
		assertThat(monitor.hasPath("{\"bucket\":\"aiptest\",\"path\":\"ai-pipeline-scripts/x\",\"object\":\"d.zip\"}")).isTrue();
	}

	@Test
	void theUploadLocationIsStoredInTheShapeTheModelPageReads() throws Exception {
		// The model page shows attributes.bucket + "/" + attributes.path + "/" + attributes.object
		JsonNode n = MAPPER.readTree(monitor.withPath(null, "aiptest", "ai-pipeline-scripts/abc", "data-feature.zip"));

		assertThat(n.path("bucket").asText()).isEqualTo("aiptest");
		assertThat(n.path("path").asText()).isEqualTo("ai-pipeline-scripts/abc");
		assertThat(n.path("object").asText()).isEqualTo("data-feature.zip");
	}

	@Test
	void existingAttributesAreKeptWhenThePathIsAdded() throws Exception {
		JsonNode n = MAPPER.readTree(monitor.withPath("{\"framework\":\"sklearn\"}", "b", "p", "o"));

		assertThat(n.path("framework").asText()).isEqualTo("sklearn");
		assertThat(n.path("bucket").asText()).isEqualTo("b");
	}

	@Test
	void attributesThatAreNotJsonAreReplacedRatherThanFailing() throws Exception {
		JsonNode n = MAPPER.readTree(monitor.withPath("garbage", "b", "p", "o"));

		assertThat(n.path("object").asText()).isEqualTo("o");
	}
}

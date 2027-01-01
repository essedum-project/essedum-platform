package com.lfn.icip.mlops.rest.service.impl;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.util.List;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.test.util.ReflectionTestUtils;

import com.lfn.icip.icipwebeditor.folder.service.ICIPFolderService;
import com.lfn.icip.icipwebeditor.model.ICIPMLFederatedModel;
import com.lfn.icip.icipwebeditor.repository.ICIPMLFederatedModelsRepository;

/**
 * Downloading the file of a model registered from a container deployment. Such a model has no stored datasource, so
 * the file is read from the MinIO location in its attributes (this used to fail with a 500).
 */
class ContainerModelDownloadTest {

	private static final String KEY = "ai-pipeline-scripts/abc/data-feature.zip";

	private ICIPMLFederatedModelsRepository repo;
	private ICIPFolderService folder;
	private ICIPMlOpsRestAdapterService service;

	@BeforeEach
	void wire() {
		repo = mock(ICIPMLFederatedModelsRepository.class);
		folder = mock(ICIPFolderService.class);
		service = new ICIPMlOpsRestAdapterService();
		ReflectionTestUtils.setField(service, "fedModelRepo", repo);
		ReflectionTestUtils.setField(service, "folderService", folder);
		ReflectionTestUtils.setField(service, "minioUrl", "http://minio:9000");
		ReflectionTestUtils.setField(service, "minioAccessKey", "ak");
		ReflectionTestUtils.setField(service, "minioSecretKey", "sk");
	}

	private void modelWith(String attributes) {
		ICIPMLFederatedModel m = new ICIPMLFederatedModel();
		m.setModelName("data-feature");
		m.setDatasource(null);
		m.setAttributes(attributes);
		when(repo.getModelByModelNameAndOrganisation("data-feature", "Leo1311")).thenReturn(List.of(m));
	}

	private static String attrs() {
		return "{\"bucket\":\"aiptest\",\"path\":\"ai-pipeline-scripts/abc\",\"object\":\"data-feature.zip\"}";
	}

	@Test
	void theRecordedFileIsReadFromMinioWithTheUploadConnection() throws Exception {
		modelWith(attrs());
		when(folder.getObjectFromMinIO("aiptest", KEY, "http://minio:9000", "ak", "sk")).thenReturn(new byte[] { 1, 2, 3 });

		ResponseEntity<byte[]> res = service.getS3FileDataAsBytes("data-feature", KEY, "Leo1311");

		assertThat(res.getStatusCode()).isEqualTo(HttpStatus.OK);
		assertThat(res.getBody()).containsExactly(1, 2, 3);
		assertThat(res.getHeaders().getContentDisposition().getFilename()).isEqualTo("data-feature.zip");
	}

	@Test
	void theFileNameWithTheBucketInFrontIsAcceptedToo() throws Exception {
		modelWith(attrs());
		when(folder.getObjectFromMinIO("aiptest", KEY, "http://minio:9000", "ak", "sk")).thenReturn(new byte[] { 9 });

		assertThat(service.getS3FileDataAsBytes("data-feature", "aiptest/" + KEY, "Leo1311").getStatusCode())
				.isEqualTo(HttpStatus.OK);
	}

	@Test
	void anyOtherFileIsRefusedAndNothingIsReadFromMinio() throws Exception {
		modelWith(attrs());

		ResponseEntity<byte[]> res = service.getS3FileDataAsBytes("data-feature", "../../secrets/other.zip", "Leo1311");

		assertThat(res.getStatusCode()).isEqualTo(HttpStatus.NOT_FOUND);
		verify(folder, never()).getObjectFromMinIO(anyString(), anyString(), anyString(), anyString(), anyString());
	}

	@Test
	void aModelWithoutAFileLocationIsNotFoundInsteadOfAServerError() throws Exception {
		modelWith(null);

		assertThat(service.getS3FileDataAsBytes("data-feature", KEY, "Leo1311").getStatusCode())
				.isEqualTo(HttpStatus.NOT_FOUND);
		modelWith("{\"bucket\":\"aiptest\"}");
		assertThat(service.getS3FileDataAsBytes("data-feature", KEY, "Leo1311").getStatusCode())
				.isEqualTo(HttpStatus.NOT_FOUND);
	}

	@Test
	void missingMinioSettingsAreReportedAsUnavailable() throws Exception {
		modelWith(attrs());
		ReflectionTestUtils.setField(service, "minioSecretKey", "");

		assertThat(service.getS3FileDataAsBytes("data-feature", KEY, "Leo1311").getStatusCode())
				.isEqualTo(HttpStatus.SERVICE_UNAVAILABLE);
	}

	@Test
	void aMinioFailureIsAServerError() throws Exception {
		modelWith(attrs());
		when(folder.getObjectFromMinIO(any(), any(), any(), any(), any())).thenThrow(new IllegalStateException("down"));

		assertThat(service.getS3FileDataAsBytes("data-feature", KEY, "Leo1311").getStatusCode())
				.isEqualTo(HttpStatus.INTERNAL_SERVER_ERROR);
	}

	@Test
	void anUnknownModelIsStillNotFound() {
		when(repo.getModelByModelNameAndOrganisation("nope", "Leo1311")).thenReturn(List.of());

		assertThat(service.getS3FileDataAsBytes("nope", KEY, "Leo1311").getStatusCode()).isEqualTo(HttpStatus.NOT_FOUND);
	}
}

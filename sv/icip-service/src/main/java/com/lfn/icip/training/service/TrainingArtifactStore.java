package com.lfn.icip.training.service;

import java.io.ByteArrayInputStream;
import java.net.URI;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import com.lfn.ai.comm.lib.util.annotation.EssedumProperty;
import com.lfn.icip.training.exception.TrainingException;
import com.lfn.icip.training.exception.TrainingException.ValidationException;

import io.minio.GetObjectArgs;
import io.minio.MinioClient;
import io.minio.PutObjectArgs;
import io.minio.RemoveObjectArgs;

@Service
public class TrainingArtifactStore {
	private static final Logger log = LoggerFactory.getLogger(TrainingArtifactStore.class);
	@EssedumProperty("icip.minio.url") private String endpoint;
	@EssedumProperty("icip.minio.access-key") private String accessKey;
	@EssedumProperty("icip.minio.secret-key") private String secretKey;
	@Value("${icip.container.minio.bucket:aiptest}") private String bucket;
	static final int MAX_DATA_BYTES = 64 * 1024 * 1024;

	private MinioClient client() {
		return MinioClient.builder().endpoint(endpoint).credentials(accessKey, secretKey).build();
	}

	String root(long projectId, String runId) {
		return "s3://" + bucket + "/" + projectId + "/" + runId + "/snapshot/";
	}

	byte[] readDataset(String uri, long projectId) {
		URI parsed;
		try {
			parsed = URI.create(uri);
		} catch (IllegalArgumentException e) {
			throw ValidationException.field("pipeline.datasetUri", "Use an s3:// URI under this project's prefix");
		}
		if (!"s3".equals(parsed.getScheme()) || !bucket.equals(parsed.getHost()) || parsed.getQuery() != null
				|| parsed.getFragment() != null || !parsed.getPath().startsWith("/" + projectId + "/")
				|| parsed.getPath().contains("/../") || parsed.getPath().endsWith("/")) {
			throw ValidationException.field("pipeline.datasetUri",
					"Use a file in s3://" + bucket + "/" + projectId + "/ (the training storage)");
		}
		try (var input = client().getObject(GetObjectArgs.builder().bucket(bucket)
				.object(parsed.getPath().substring(1)).build())) {
			byte[] data = input.readNBytes(MAX_DATA_BYTES + 1);
			if (data.length > MAX_DATA_BYTES) {
				throw ValidationException.field("pipeline.datasetUri", "Dataset snapshot exceeds 64 MiB");
			}
			return data;
		} catch (TrainingException e) {
			throw e;
		} catch (Exception e) {
			log.error("Cannot snapshot dataset from training storage", e);
			throw new TrainingException(HttpStatus.SERVICE_UNAVAILABLE, "DATASET_UNAVAILABLE",
					"Cannot read the dataset file from training storage; check the file and storage configuration", true);
		}
	}

	void write(String root, Map<String, byte[]> files) {
		URI uri = URI.create(root);
		MinioClient client;
		try {
			client = client();
		} catch (IllegalArgumentException | NullPointerException e) {
			log.error("Training artifact storage is not configured", e);
			throw new TrainingException(HttpStatus.SERVICE_UNAVAILABLE, "STORAGE_UNAVAILABLE",
					"Training artifact storage is not configured", true);
		}
		List<String> written = new ArrayList<>();
		if (TransactionSynchronizationManager.isSynchronizationActive()) {
			TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
				@Override public void afterCompletion(int status) {
					if (status != STATUS_COMMITTED) {
						remove(client, written);
					}
				}
			});
		}
		try {
			for (var file : files.entrySet()) {
				String key = uri.getPath().substring(1) + file.getKey();
				written.add(key);
				client.putObject(PutObjectArgs.builder().bucket(bucket).object(key)
						.stream(new ByteArrayInputStream(file.getValue()), file.getValue().length, -1).build());
			}
		} catch (Exception e) {
			if (!TransactionSynchronizationManager.isSynchronizationActive()) {
				remove(client, written);
			}
			log.error("Cannot persist training snapshot", e);
			throw new TrainingException(HttpStatus.SERVICE_UNAVAILABLE, "STORAGE_UNAVAILABLE",
					"Cannot persist the pipeline snapshot in training storage", true);
		}
	}

	private void remove(MinioClient client, List<String> keys) {
		for (String key : keys) {
			try {
				client.removeObject(RemoveObjectArgs.builder().bucket(bucket).object(key).build());
			} catch (Exception e) {
				log.error("Cannot clean up rolled-back training snapshot object {}", key, e);
			}
		}
	}
}
